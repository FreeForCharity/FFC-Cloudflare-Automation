"""SendGrid gives a sending name like em1234, and link names like url1234. Ask for those numbered names, slowly."""
import sys, concurrent.futures as cf
sys.path.insert(0, ".tmp-mfgu3i")
import look
d, s = sys.argv[1:]
names = [f"em{i}" for i in range(10000)] + [f"url{i}" for i in range(10000)]
look.ip(s); hit = 0; bad = 0
with cf.ThreadPoolExecutor(20) as ex:
    for n, (rc, o) in zip(names, ex.map(lambda n: look.ask(f"{n}.{d}", "CNAME", s), names)):
        if rc == "NOERROR": print("HIT", n, o); hit += 1
        elif rc != "NXDOMAIN": bad += 1
print("SG", d, "asked", len(names), "hits", hit, "unanswered", bad)
