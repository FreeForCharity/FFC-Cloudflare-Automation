case "$1" in
 a) python3 .tmp2-mfgu3i/htmldiff.py https://avengedfastpitch.org/ https://avengedfastpitch.org/contact/;;
 b) python3 .tmp2-mfgu3i/htmldiff.py https://cucu-il.org/ https://cucu-il.org/calendar/; echo "HD STG $(curl -s http://staging.cucu-il.org/ | head -c 300 | tr '\n' ' ')";;
esac
