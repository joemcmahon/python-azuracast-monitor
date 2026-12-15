#!/bin/sh
# Stack-scoped restarter. Only touches containers labelled
# az-monitor.stack=$STACK, so a test stack never restarts production.
#
#   STACK            stack label to manage (default: prod)
#   RESTART_AT       daily restart time, zero-padded HH:MM (default: 05:00)
#   RESTARTER_STATE  file recording the day of the last daily restart
# Test hooks: DOCKER (binary), RUN_ONCE=1, NOW_HM, NOW_DAY.

STACK="${STACK:-prod}"
RESTART_AT="${RESTART_AT:-05:00}"
STATE="${RESTARTER_STATE:-/tmp/restarter.last}"
DOCKER="${DOCKER:-docker}"
FILTER="label=az-monitor.stack=$STACK"
first=1

while :; do
    hm="${NOW_HM:-$(date +%H:%M)}"
    today="${NOW_DAY:-$(date +%Y-%m-%d)}"
    last=""
    [ -f "$STATE" ] && last="$(cat "$STATE")"

    # (a) Restart anything the healthcheck has marked unhealthy.
    for id in $($DOCKER ps -q --filter "$FILTER" --filter health=unhealthy); do
        echo "restarting unhealthy container $id"
        $DOCKER restart "$id"
    done

    # (b) Once per calendar day, at or after RESTART_AT.
    # Compare zero-padded HH:MM strings.
    if [ "$hm" = "$RESTART_AT" ] || [ "$hm" \> "$RESTART_AT" ]; then
        if [ "$last" != "$today" ]; then
            if [ -z "$last" ] && [ "$first" = 1 ]; then
                # Started after the restart time with no record: do not
                # restart on every redeploy; just record today.
                echo "$today" > "$STATE"
            else
                for id in $($DOCKER ps -q --filter "$FILTER"); do
                    echo "daily restart of container $id"
                    $DOCKER restart "$id"
                done
                echo "$today" > "$STATE"
            fi
        fi
    fi

    first=0
    [ "$RUN_ONCE" = 1 ] && exit 0
    sleep 60
done
