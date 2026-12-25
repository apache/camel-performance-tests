#!/bin/bash
#
# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

# Runs the SEDA to slow HTTP test with virtual threads off and on. See README.md for the settings.
cd "$(dirname "$0")" || exit 1

CAMEL_VERSION=${CAMEL_VERSION:-4.24.0}
CLIENTS=${CLIENTS:-http}
LIMITS=${LIMITS:-"10 100 1000"}
RATE=${RATE:-}
DELAY=${DELAY:-500}
CORES=${CORES:-}
HEAP=${HEAP:-512m}
ROUNDS=${ROUNDS:-3}
WARMUP=${WARMUP:-30}
MEASURE=${MEASURE:-60}
JFR=${JFR:-}
APP_OPTS=${APP_OPTS:-}
SLOW_PORT=${SLOW_PORT:-9091}
APP_PORT=${APP_PORT:-8085}
MVN=${MVN:-mvn}
JAVA=${JAVA_HOME:+$JAVA_HOME/bin/}java

NAME=results/$(date +%Y%m%d-%H%M%S)
OUT=$NAME.jsonl
PACKAGE=org.apache.camel.tests.virtualthreads
case $(uname) in
  MINGW* | MSYS* | CYGWIN*) CP="target/classes;target/lib/*" ;;
  *) CP="target/classes:target/lib/*" ;;
esac

listening() { (: < "/dev/tcp/localhost/$1") 2> /dev/null; }

# orders per second: RATE, or 80% of what the limit can handle
rate_of() {
  local limit=${1#perTask}
  [ "$limit" = default ] && limit=1
  if [ -n "$RATE" ]; then
    echo "$RATE"
  elif [ -n "$limit" ]; then
    awk "BEGIN { print $limit * 1000 / $DELAY * 0.8 }"
  fi
}

run() { # round virtual limit client
  local round=$1 virtual=$2 limit=$3 client=$4 ready= rate opts json
  rate=$(rate_of "$limit")
  opts="-Xms$HEAP -Xmx$HEAP $APP_OPTS"
  [ -n "$CORES" ] && opts="$opts -XX:ActiveProcessorCount=$CORES"
  [ -n "$JFR" ] && opts="$opts -Djfr=$NAME-$client-$limit-virtual-$virtual-$round.jfr"

  # shellcheck disable=SC2086
  "$JAVA" $opts -Dcamel.threads.virtual.enabled="$virtual" -Dclient="$client" -Dlimit="$limit" \
    -Dport="$APP_PORT" -Dslow="http://localhost:$SLOW_PORT/" -cp "$CP" $PACKAGE.SedaSlowHttpApp > results/app.log 2>&1 &
  app=$!
  for _ in $(seq 1 120); do
    curl -sf -m 1 -o /dev/null "localhost:$APP_PORT/ready" && ready=1 && break
    kill -0 $app 2> /dev/null || break
    sleep 0.5
  done
  if [ -z "$ready" ]; then
    echo "round $round, $client, limit $limit, virtual $virtual: the Camel application did not start, see results/app.log"
    exit 1
  fi
  json=$("$JAVA" -Xmx256m -cp "$CP" $PACKAGE.LoadGenerator "http://localhost:$APP_PORT" "$rate" "$WARMUP" "$MEASURE" \
    2> results/load.log | grep '^{')
  kill $app
  wait $app 2> /dev/null
  app=
  if [ -z "$json" ]; then
    echo "round $round, $client, limit $limit, virtual $virtual FAILED, see results/app.log and results/load.log"
    exit 1
  fi
  echo "{\"round\":$round,\"delay\":$DELAY,\"heap\":\"$HEAP\",\"camel\":\"$CAMEL_VERSION\",${json#\{}" | tee -a "$OUT"
}

for limit in $LIMITS; do
  if [ -z "$(rate_of "$limit")" ]; then
    echo "$limit has no limit, so set RATE"
    exit 1
  fi
done
for port in $SLOW_PORT $APP_PORT; do
  if listening "$port"; then
    echo "port $port is in use"
    exit 1
  fi
done

"$MVN" -q clean package -Dcamel.version="$CAMEL_VERSION" || exit 1
mkdir -p results
app=
slow=
trap 'kill $app $slow 2> /dev/null' EXIT
"$JAVA" -Xmx512m -cp "$CP" $PACKAGE.SlowService "$SLOW_PORT" "$DELAY" > results/slow-service.log 2>&1 &
slow=$!

for round in $(seq 1 "$ROUNDS"); do
  # change the order in every round, so that neither mode always goes first
  if [ $((round % 2)) -eq 1 ]; then modes="false true"; else modes="true false"; fi
  for limit in $LIMITS; do
    for client in $CLIENTS; do
      for virtual in $modes; do
        run "$round" "$virtual" "$limit" "$client"
      done
    done
  done
done
echo "Results: $OUT"
