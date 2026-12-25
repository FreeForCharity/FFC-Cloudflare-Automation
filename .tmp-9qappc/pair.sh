set +e
for f in raw/*_live.jpg; do n=$(basename "$f" _live.jpg); c=raw/${n}_copy.jpg; [ -f "$c" ] || continue
 w=640; case $n in *390) w=300;; esac
 convert "$f" -resize ${w}x -bordercolor red -border 2 /tmp/a.png; convert "$c" -resize ${w}x -bordercolor blue -border 2 /tmp/b.png
 convert /tmp/a.png /tmp/b.png -background white +append -quality 62 out/$n.jpg; done
ls -la out | tail -n +2 | wc -l
