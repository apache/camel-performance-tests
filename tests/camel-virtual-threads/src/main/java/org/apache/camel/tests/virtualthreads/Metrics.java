/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package org.apache.camel.tests.virtualthreads;

import java.io.IOException;
import java.lang.management.GarbageCollectorMXBean;
import java.lang.management.ManagementFactory;
import java.lang.management.ThreadMXBean;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicLongArray;
import java.util.concurrent.atomic.LongAdder;

import com.sun.management.OperatingSystemMXBean;
import jdk.jfr.Configuration;
import jdk.jfr.Recording;

/**
 * Measures the Camel app between start and stop.
 */
class Metrics {

    // one bucket per millisecond of latency, the last one for everything slower
    private static final int BUCKETS = 120_000;

    private final String limit;
    private final OperatingSystemMXBean os = (OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
    private final ThreadMXBean threads = ManagementFactory.getThreadMXBean();

    private volatile AtomicLongArray latencies = new AtomicLongArray(BUCKETS + 1);
    private final LongAdder failed = new LongAdder();
    private final LongAdder onVirtual = new LongAdder();
    private volatile boolean measuring;
    private volatile long maxHeap;
    private volatile long maxRss;
    private long startNanos;
    private long startCpu;
    private long startGcCount;
    private long startGcMillis;
    private Recording recording;

    Metrics(String limit) {
        this.limit = limit;
        Thread.ofPlatform().daemon().name("sampler").start(this::sample);
    }

    /** An order is done: the latency counts from when it should have been sent. */
    void done(long sentAtMicros) {
        long millis = (nowMicros() - sentAtMicros) / 1000;
        latencies.incrementAndGet((int) Math.clamp(millis, 0, BUCKETS));
        if (Thread.currentThread().isVirtual()) {
            onVirtual.increment();
        }
    }

    void failed() {
        failed.increment();
    }

    synchronized void start() throws Exception {
        if (System.getProperty("jfr") != null) {
            recording = new Recording(Configuration.getConfiguration("profile"));
            recording.start();
        }
        latencies = new AtomicLongArray(BUCKETS + 1);
        failed.reset();
        onVirtual.reset();
        maxHeap = 0;
        maxRss = 0;
        threads.resetPeakThreadCount();
        startGcCount = gc(true);
        startGcMillis = gc(false);
        startCpu = os.getProcessCpuTime();
        startNanos = System.nanoTime();
        measuring = true;
    }

    synchronized String stop() throws Exception {
        measuring = false;
        double seconds = (System.nanoTime() - startNanos) / 1e9;
        double cpuMillis = (os.getProcessCpuTime() - startCpu) / 1e6;
        int processors = Runtime.getRuntime().availableProcessors();
        AtomicLongArray l = latencies;
        long count = 0;
        for (int i = 0; i <= BUCKETS; i++) {
            count += l.get(i);
        }
        String answer = String.format(Locale.ROOT,
                "{\"virtual\":%s,\"limit\":\"%s\",\"seconds\":%.1f,\"done\":%d,\"perSecond\":%.1f,\"p50ms\":%d,\"p99ms\":%d,"
                                          + "\"failed\":%d,\"onVirtualThreads\":%d,\"processors\":%d,\"cpuPercent\":%.1f,"
                                          + "\"cpuMsPerMessage\":%.3f,\"maxHeapMb\":%d,"
                                          + "\"maxRssMb\":%d,\"gcCount\":%d,\"gcMillis\":%d,\"peakPlatformThreads\":%d}",
                Boolean.getBoolean("camel.threads.virtual.enabled"), limit, seconds, count, count / seconds,
                percentile(l, count, 0.50), percentile(l, count, 0.99), failed.sum(), onVirtual.sum(), processors,
                cpuMillis / (seconds * 1000 * processors) * 100, cpuMillis / count,
                maxHeap >> 20, maxRss >> 20, gc(true) - startGcCount, gc(false) - startGcMillis,
                threads.getPeakThreadCount());
        if (recording != null) {
            recording.stop();
            recording.dump(Path.of(System.getProperty("jfr")));
            recording.close();
        }
        return answer;
    }

    private static long percentile(AtomicLongArray l, long count, double p) {
        long rank = (long) Math.ceil(count * p);
        long seen = 0;
        for (int i = 0; i <= BUCKETS; i++) {
            seen += l.get(i);
            if (seen >= rank && count > 0) {
                return i;
            }
        }
        return -1;
    }

    private static long gc(boolean collections) {
        return ManagementFactory.getGarbageCollectorMXBeans().stream()
                .mapToLong(collections ? GarbageCollectorMXBean::getCollectionCount
                        : GarbageCollectorMXBean::getCollectionTime)
                .sum();
    }

    /** Every 2 seconds: the heap in use, and the memory of the whole process (RSS). */
    private void sample() {
        try {
            while (true) {
                Thread.sleep(2000);
                if (measuring) {
                    Runtime r = Runtime.getRuntime();
                    maxHeap = Math.max(maxHeap, r.totalMemory() - r.freeMemory());
                    maxRss = Math.max(maxRss, rss());
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private static long rss() {
        long pid = ProcessHandle.current().pid();
        try {
            Path status = Path.of("/proc/self/status");
            if (Files.exists(status)) {
                String line = Files.readAllLines(status).stream().filter(s -> s.startsWith("VmRSS")).findFirst().orElse("0");
                return Long.parseLong(line.replaceAll("\\D", "")) * 1024;
            }
            // Windows: the last column of tasklist is the working set in KB
            Process p = new ProcessBuilder("tasklist", "/FI", "PID eq " + pid, "/FO", "CSV", "/NH").start();
            String line = new String(p.getInputStream().readAllBytes()).trim();
            return Long.parseLong(line.substring(line.lastIndexOf(",\"") + 2).replaceAll("\\D", "")) * 1024;
        } catch (IOException | RuntimeException e) {
            return -1;
        }
    }

    private static long nowMicros() {
        return ChronoUnit.MICROS.between(Instant.EPOCH, Instant.now());
    }
}
