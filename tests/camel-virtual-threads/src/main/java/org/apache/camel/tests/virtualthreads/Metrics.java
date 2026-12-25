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
import java.lang.management.MemoryPoolMXBean;
import java.lang.management.MemoryType;
import java.lang.management.ThreadMXBean;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.atomic.AtomicLongArray;
import java.util.concurrent.atomic.LongAccumulator;
import java.util.concurrent.atomic.LongAdder;
import java.util.function.IntSupplier;
import java.util.stream.Collectors;

import javax.management.Notification;
import javax.management.NotificationEmitter;
import javax.management.openmbean.CompositeData;

import com.sun.management.GarbageCollectionNotificationInfo;
import com.sun.management.OperatingSystemMXBean;
import jdk.jfr.Configuration;
import jdk.jfr.Recording;

/**
 * Measures the Camel app between start and stop.
 */
class Metrics {

    // one bucket per millisecond of latency, the last one for everything slower
    private static final int BUCKETS = 120_000;

    private final String client;
    private final String limit;
    private final IntSupplier queueSize;
    private final OperatingSystemMXBean os = (OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
    private final ThreadMXBean threads = ManagementFactory.getThreadMXBean();

    private volatile AtomicLongArray latencies = new AtomicLongArray(BUCKETS + 1);
    private final LongAdder failed = new LongAdder();
    private final LongAdder onVirtual = new LongAdder();
    private volatile boolean measuring;
    // -1 when it was not measured
    private final LongAccumulator maxHeapAfterGc = new LongAccumulator(Long::max, -1);
    private volatile long maxRss;
    private volatile int maxQueue;
    private long startNanos;
    private long startCpu;
    private long startGcCount;
    private long startGcMillis;
    private Recording recording;

    Metrics(String client, String limit, IntSupplier queueSize) {
        this.client = client;
        this.limit = limit;
        this.queueSize = queueSize;
        Set<String> heapPools = ManagementFactory.getMemoryPoolMXBeans().stream()
                .filter(p -> p.getType() == MemoryType.HEAP).map(MemoryPoolMXBean::getName).collect(Collectors.toSet());
        for (GarbageCollectorMXBean gc : ManagementFactory.getGarbageCollectorMXBeans()) {
            ((NotificationEmitter) gc).addNotificationListener((n, handback) -> afterGc(n, heapPools), null, null);
        }
        Thread.ofPlatform().daemon().name("sampleRss").start(() -> sample(2000, () -> maxRss = Math.max(maxRss, rss())));
        Thread.ofPlatform().daemon().name("sampleQueue")
                .start(() -> sample(100, () -> maxQueue = Math.max(maxQueue, queueSize.getAsInt())));
    }

    /**
     * An order is done: the latency counts from when it should have been sent.
     *
     * @param virtual whether a virtual thread took the order from the queue
     */
    void done(long sentAtMicros, boolean virtual) {
        long millis = (nowMicros() - sentAtMicros) / 1000;
        latencies.incrementAndGet((int) Math.clamp(millis, 0, BUCKETS));
        if (virtual) {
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
        maxHeapAfterGc.reset();
        maxRss = -1;
        maxQueue = 0;
        threads.resetPeakThreadCount();
        startGcCount = gc(true);
        startGcMillis = gc(false);
        startCpu = os.getProcessCpuTime();
        startNanos = System.nanoTime();
        measuring = true;
    }

    synchronized String stop() throws Exception {
        measuring = false;
        int endQueue = queueSize.getAsInt();
        double seconds = (System.nanoTime() - startNanos) / 1e9;
        double cpuMillis = (os.getProcessCpuTime() - startCpu) / 1e6;
        int processors = Runtime.getRuntime().availableProcessors();
        AtomicLongArray l = latencies;
        long count = 0;
        for (int i = 0; i <= BUCKETS; i++) {
            count += l.get(i);
        }
        String answer = String.format(Locale.ROOT,
                "{\"client\":\"%s\",\"virtual\":%s,\"limit\":\"%s\",\"seconds\":%.1f,\"done\":%d,"
                                          + "\"perSecond\":%.1f,\"p50ms\":%d,\"p99ms\":%d,"
                                          + "\"failed\":%d,\"onVirtualThreads\":%d,\"processors\":%d,\"cpuPercent\":%.1f,"
                                          + "\"cpuMsPerMessage\":%.3f,\"endQueue\":%d,\"maxQueue\":%d,"
                                          + "\"maxHeapAfterGcMb\":%d,"
                                          + "\"maxRssMb\":%d,\"gcCount\":%d,\"gcMillis\":%d,\"peakPlatformThreads\":%d}",
                client, Boolean.getBoolean("camel.threads.virtual.enabled"), limit, seconds, count, count / seconds,
                percentile(l, count, 0.50), percentile(l, count, 0.99), failed.sum(), onVirtual.sum(), processors,
                cpuMillis / (seconds * 1000 * processors) * 100, cpuMillis / count,
                endQueue, Math.max(maxQueue, endQueue), maxHeapAfterGc.get() >> 20, maxRss >> 20,
                gc(true) - startGcCount, gc(false) - startGcMillis, threads.getPeakThreadCount());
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

    /** The heap in use after a GC, so without the garbage that was not collected yet. */
    private void afterGc(Notification notification, Set<String> heapPools) {
        if (!measuring
                || !GarbageCollectionNotificationInfo.GARBAGE_COLLECTION_NOTIFICATION.equals(notification.getType())) {
            return;
        }
        GarbageCollectionNotificationInfo info
                = GarbageCollectionNotificationInfo.from((CompositeData) notification.getUserData());
        // the Remark and Cleanup pauses of G1 do not collect the young generation
        if (!"G1 Concurrent GC".equals(info.getGcName())) {
            maxHeapAfterGc.accumulate(info.getGcInfo().getMemoryUsageAfterGc().entrySet().stream()
                    .filter(e -> heapPools.contains(e.getKey())).mapToLong(e -> e.getValue().getUsed()).sum());
        }
    }

    private void sample(long everyMillis, Runnable sampler) {
        try {
            while (true) {
                Thread.sleep(everyMillis);
                if (measuring) {
                    sampler.run();
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** The memory of the whole process. */
    private static long rss() {
        long pid = ProcessHandle.current().pid();
        try {
            Path status = Path.of("/proc/self/status");
            if (Files.exists(status)) {
                String line = Files.readAllLines(status).stream().filter(s -> s.startsWith("VmRSS")).findFirst().orElse("0");
                return Long.parseLong(line.replaceAll("\\D", "")) * 1024;
            }
            if (!System.getProperty("os.name").startsWith("Windows")) {
                // macOS: in KB
                Process p = new ProcessBuilder("ps", "-o", "rss=", "-p", String.valueOf(pid)).start();
                return Long.parseLong(new String(p.getInputStream().readAllBytes()).trim()) * 1024;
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
