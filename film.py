"""Runs the real commands and keeps what each said and when, for the film."""
import json, os, subprocess, threading, time
began = time.monotonic(); seen = []; lists = []; done = threading.Event()
now = lambda: round(time.monotonic() - began, 3)
def run(shown, real=None, must=False):
    seen.append([now(), "$", shown])
    p = subprocess.Popen(["bash", "-c", real or shown], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    for line in p.stdout: seen.append([now(), "", line.decode(errors="replace").rstrip("\n")])
    code = p.wait(); seen.append([now(), "end", str(code)])
    assert code == 0 or not must, seen[-5:]
def watch():
    while not done.is_set():
        said = subprocess.run(["vx", "machine", "list"], capture_output=True, text=True).stdout
        lists.append([now(), said]); time.sleep(0.1)
run("uname -r")
run("python3 runner/brainmap.py start build/guest-doom build/freedoom1.wad", must=True)
run("vx machine list"); run("vx point list")
t = threading.Thread(target=watch); t.start(); time.sleep(0.5)
run("python3 runner/brainmap.py map 60", "python3 runner/brainmap.py map 60 --out made", must=True)
done.set(); t.join()
json.dump({"seen": seen, "lists": lists}, open("film.json", "w"), indent=0)
for row in seen: print(*row)
print(len(lists)); [print(at, text) for at, text in lists[:: max(1, len(lists) // 6)]]
