python3 .tmp-mfgu3i/look.py $(awk -v n=$1 'NF && (NR-1)%14==n' .tmp2-mfgu3i/domains.txt)
