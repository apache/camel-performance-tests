# Virtual threads end-to-end tests

These tests compare Camel with virtual threads on and off (`camel.threads.virtual.enabled`), with the same limits in both
modes. They need Java 21 or later, Maven, bash and curl.

## SEDA to a slow HTTP service

```
LoadGenerator --POST /order--> platform-http --> seda --> http or netty-http --> SlowService
```

The load generator, the Camel application and the slow service are separate processes, so that only the Camel
application is measured.

* The load generator sends at a fixed rate, also when Camel falls behind.
* The Camel application answers 202 as soon as the order is on the SEDA queue.
* The latency starts at the time the order should have been sent, and ends when the response of the slow service has
  arrived. So it includes the time in the queue.

Run it with the defaults (about 30 minutes):

```bash
./run.sh
```

Or with your own settings, for example limits of 1,000, 5,000 and 10,000 messages in flight:

```bash
DELAY=5000 LIMITS="perTask1000 perTask5000 perTask10000" ./run.sh
```

| Setting | Default | Description |
|---|---|---|
| `CLIENTS` | `http` | The HTTP component that calls the slow service: `http`, `netty-http`, or both (`"http netty-http"`). `http` keeps the thread waiting for the response, `netty-http` does not, so with `netty-http` only the number of connections limits the orders handled at once |
| `LIMITS` | `10 100 1000` | Orders handled at once: a number (SEDA consumers and HTTP connections), `default` (the defaults of Camel), `perTask` (`virtualThreadPerTask=true` without a limit) or for example `perTask100` (the same with `concurrentConsumers=100`) |
| `RATE` | 80% of what the limit can handle | Orders per second. Required for `perTask` |
| `DELAY` | `500` | Delay of the slow service in milliseconds |
| `CORES` | all | Processors the JVM of the Camel application uses (`-XX:ActiveProcessorCount`). This does not pin the process to these cores |
| `HEAP` | `512m` | Heap of the Camel application |
| `ROUNDS` | `3` | Rounds per limit and mode |
| `WARMUP`, `MEASURE` | `30`, `60` | Seconds. With a long delay, the warm-up must be longer than the delay |
| `JFR` | | Set to `1` to save a JFR recording of the measured time of each run |
| `APP_OPTS` | | More JVM options for the Camel application |
| `CAMEL_VERSION` | `4.24.0` | |
| `MVN`, `JAVA_HOME` | `mvn`, `java` of the path | |

With thousands of messages in flight, the limit of open files may have to be raised first (`ulimit -n`).

Each run adds a line of JSON to a file in `results`: throughput, p50 and p99 latency, CPU, SEDA queue size, heap after GC, RSS,
GC and the peak number of platform threads. `-1` means not measured, for example when there was no GC. `onVirtualThreads`
counts the orders that a virtual thread took from the queue. When Camel does not keep up, the SEDA queue keeps growing
(`endQueue` is close to `maxQueue`), and the latency depends on how long the test runs.
