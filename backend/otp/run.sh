#!/usr/bin/env bash
# OpenTripPlanner for FoodPath: walking and transit times from a starting point to each place.
#   otp/run.sh fetch    download Indiana OpenStreetMap and the transit timetables that are current
#   otp/run.sh build    build the graph (about 10 min, ~8 GB memory) into otp/graph/graph.obj
#   otp/run.sh serve    serve it on http://localhost:${OTP_PORT:-8080} (GraphQL at /otp/gtfs/v1)
# Rebuild after fetching new timetables: feeds expire, and an expired one silently gives no buses.
set -euo pipefail
cd "$(dirname "$0")"
if [ -z "${JAVA:-}" ]; then
  for j in bin/jdk-21*/Contents/Home/bin/java bin/jdk-21*/bin/java; do [ -x "$j" ] && JAVA="$j" && break; done
fi
JAVA="${JAVA:-java}"   # needs Java 21+
JAR="$(ls bin/otp-*-shaded.jar | tail -1)"
case "${1:-}" in
  fetch)
    curl -fL -o graph/indiana.osm.pbf https://download.geofabrik.de/north-america/us/indiana-latest.osm.pbf
    python3 ../scripts/otp_fetch_gtfs.py ;;
  build) "$JAVA" -Xmx${OTP_MEMORY:-10G} -jar "$JAR" --build --save graph ;;
  serve) "$JAVA" -Xmx${OTP_MEMORY:-6G} -jar "$JAR" --load --port "${OTP_PORT:-8080}" graph ;;
  *) echo "usage: $0 fetch|build|serve" >&2; exit 2 ;;
esac
