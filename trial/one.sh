mode=$1; site=$2; k=$(echo "$mode-$site" | tr '/' _); W=$PWD; mkdir -p /tmp/o/$k/ws/artifacts /tmp/o/$k/ws/scripts; cp trial/scripts/*.cjs /tmp/o/$k/ws/scripts/
cd /tmp/pw; URL=https://$site/ SMOKE_MODE=$mode SMOKE_DONATION_SCOPE= SMOKE_DONATION_PAGE=/donate/ GITHUB_WORKSPACE=/tmp/o/$k/ws GITHUB_STEP_SUMMARY=/tmp/o/$k/sum timeout 150 node visual.js >/tmp/o/$k/log 2>&1; r=$?
{ echo "@@ $mode $site exit=$r"; grep -E '::(warning|error)|403 shape|Error' /tmp/o/$k/log | sed 's/::/<>/g' | cut -c1-420 | head -14; } >/tmp/o/$k/out
