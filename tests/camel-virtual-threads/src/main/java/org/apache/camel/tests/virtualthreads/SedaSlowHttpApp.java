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

import org.apache.camel.Exchange;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.component.seda.SedaEndpoint;
import org.apache.camel.main.Main;

/**
 * Accepts orders over HTTP, puts them on a SEDA queue, and calls the slow service for each of them.
 *
 * System properties: client (http or netty-http), limit (orders handled at once, "default" for the defaults of Camel,
 * "perTask" for a new thread per order without a limit, or "perTask100" for a new thread per order and at most 100 at
 * once), port, slow (URL of the slow service), jfr (file for a recording of the measured time), and
 * camel.threads.virtual.enabled.
 */
public class SedaSlowHttpApp {

    public static void main(String[] args) throws Exception {
        String limit = System.getProperty("limit", "default");
        String client = System.getProperty("client", "http");
        String slow = System.getProperty("slow", "http://localhost:9090/");
        boolean netty = "netty-http".equals(client);
        if (!netty && !"http".equals(client)) {
            throw new IllegalArgumentException("client must be http or netty-http: " + client);
        }

        Main main = new Main();
        main.addInitialProperty("camel.server.enabled", "true");
        main.addInitialProperty("camel.server.port", System.getProperty("port", "8080"));
        main.configure().addRoutesBuilder(new RouteBuilder() {
            @Override
            public void configure() {
                // the same limit for the consumers and for the connections, in both modes. netty-http does not keep the
                // consumer waiting for the response, so there only the connections limit the orders handled at once
                String consumers = "";
                String connections = "";
                if (!"default".equals(limit)) {
                    boolean perTask = limit.startsWith("perTask");
                    String max = perTask ? limit.substring(7) : limit;
                    if (perTask) {
                        consumers = "&virtualThreadPerTask=true";
                    }
                    if (max.isEmpty()) {
                        max = "20000";
                    } else {
                        consumers += "&limitConcurrentConsumers=false&concurrentConsumers=" + max;
                    }
                    connections = netty
                            ? "?producerPoolMaxTotal=" + max + "&producerPoolMaxIdle=" + max
                            : "?connectionsPerRoute=" + max + "&maxTotalConnections=" + max;
                }
                SedaEndpoint work = endpoint("seda:work?size=100000" + consumers, SedaEndpoint.class);
                Metrics metrics = new Metrics(client, limit, work::getCurrentQueueSize);

                onException(Exception.class).handled(true).process(e -> metrics.failed());

                from("platform-http:/order").routeId("accept")
                        .setProperty("sentAt", header("X-Sent-At").convertTo(Long.class))
                        .removeHeaders("*")
                        .setBody(constant("order"))
                        .to("seda:work?size=100000&waitForTaskToComplete=Never")
                        .setHeader(Exchange.HTTP_RESPONSE_CODE, constant(202))
                        .setBody(constant("accepted"));

                from(work).routeId("work")
                        // the thread that takes the order: with netty-http, the response arrives on a thread of Netty
                        .process(e -> e.setProperty("virtual", Thread.currentThread().isVirtual()))
                        .to((netty ? "netty-http:" : "") + slow + connections)
                        .process(e -> metrics.done(e.getProperty("sentAt", Long.class),
                                e.getProperty("virtual", Boolean.class)));

                from("platform-http:/ready").setBody(constant("ready"));
                from("platform-http:/measure/start").process(e -> metrics.start()).setBody(constant("started"));
                from("platform-http:/measure/stop").process(e -> e.getMessage().setBody(metrics.stop()));
            }
        });
        main.run();
    }
}
