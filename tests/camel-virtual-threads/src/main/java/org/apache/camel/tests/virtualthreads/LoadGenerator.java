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

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.LongAccumulator;
import java.util.concurrent.atomic.LongAdder;

/**
 * Sends orders to the Camel app at a fixed rate, and prints what the app measured.
 *
 * Arguments: [app URL] [orders per second] [warm-up seconds] [measured seconds]
 */
public class LoadGenerator {

    // a fixed number of connections: without it, Windows ran out of them at 1,600 orders per second
    private static final int SENDERS = 64;

    private static final HttpClient CLIENT = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).build();

    public static void main(String[] args) throws Exception {
        String app = args.length > 0 ? args[0] : "http://localhost:8080";
        double rate = args.length > 1 ? Double.parseDouble(args[1]) : 16;
        int warmup = args.length > 2 ? Integer.parseInt(args[2]) : 15;
        int seconds = args.length > 3 ? Integer.parseInt(args[3]) : 60;

        long orders = (long) (rate * (warmup + seconds));
        AtomicLong next = new AtomicLong();
        LongAdder notAccepted = new LongAdder();
        LongAccumulator maxLateMillis = new LongAccumulator(Long::max, 0);
        long startNanos = System.nanoTime();
        long startMicros = ChronoUnit.MICROS.between(Instant.EPOCH, Instant.now());

        ExecutorService senders = Executors.newFixedThreadPool(SENDERS);
        for (int i = 0; i < SENDERS; i++) {
            senders.submit(() -> {
                long order;
                while ((order = next.getAndIncrement()) < orders) {
                    // the timetable is fixed: order 0 at 0 s, order 1 at 1/rate s, and so on
                    long due = (long) (order * 1e9 / rate);
                    long wait = startNanos + due - System.nanoTime();
                    if (wait > 0) {
                        TimeUnit.NANOSECONDS.sleep(wait);
                    } else if (due > warmup * 1_000_000_000L) {
                        maxLateMillis.accumulate(-wait / 1_000_000);
                    }
                    if (!send(app, startMicros + due / 1000)) {
                        notAccepted.increment();
                    }
                }
                return null;
            });
        }

        Thread.sleep(warmup * 1000L);
        get(app + "/measure/start");
        senders.shutdown();
        if (!senders.awaitTermination(seconds + 60L, TimeUnit.SECONDS)) {
            System.out.println("NOT VALID: the orders could not be sent in time");
            System.exit(1);
        }
        String measured = get(app + "/measure/stop");
        System.out.println("{\"rate\":" + rate + ",\"notAccepted\":" + notAccepted + ",\"maxLateMs\":" + maxLateMillis
                           + "," + measured.substring(1));
        System.exit(0);
    }

    /** Sends one order with the time it was due, not the time it really left. */
    private static boolean send(String app, long dueMicros) {
        try {
            HttpRequest request = HttpRequest.newBuilder(URI.create(app + "/order"))
                    .header("X-Sent-At", String.valueOf(dueMicros))
                    .POST(HttpRequest.BodyPublishers.ofString("order"))
                    .build();
            return CLIENT.send(request, HttpResponse.BodyHandlers.discarding()).statusCode() == 202;
        } catch (Exception e) {
            return false;
        }
    }

    private static String get(String url) throws Exception {
        return CLIENT.send(HttpRequest.newBuilder(URI.create(url)).build(), HttpResponse.BodyHandlers.ofString()).body();
    }
}
