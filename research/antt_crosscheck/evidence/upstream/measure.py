import json, os, subprocess, sys, threading, time

def tree_pids(root):
    seen = {root}
    stack = [root]
    try:
        entries = [d for d in os.listdir('/proc') if d.isdigit()]
    except Exception:
        return seen
    children = {}
    for d in entries:
        try:
            with open(f'/proc/{d}/stat') as f:
                s = f.read()
            r = s.rfind(')')
            ppid = int(s[r+2:].split()[1])
            children.setdefault(ppid, []).append(int(d))
        except Exception:
            pass
    while stack:
        cur = stack.pop()
        for c in children.get(cur, []):
            if c not in seen:
                seen.add(c)
                stack.append(c)
    return seen

def tree_rss_kb(root):
    total = 0
    for p in tree_pids(root):
        try:
            with open(f'/proc/{p}/status') as f:
                for line in f:
                    if line.startswith('VmRSS:'):
                        total += int(line.split()[1])
                        break
        except Exception:
            pass
    return total

out_path = sys.argv[1]
log_path = sys.argv[2]
cmd = sys.argv[3:]

t0 = time.time()
state = {'peak': 0}
with open(log_path, 'wb') as lf:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    stop = threading.Event()
    def sampler():
        while not stop.is_set():
            try:
                state['peak'] = max(state['peak'], tree_rss_kb(p.pid))
            except Exception:
                pass
            time.sleep(0.5)
    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    for line in iter(p.stdout.readline, b''):
        lf.write(line)
        lf.flush()
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    rc = p.wait()
    stop.set()
    th.join(timeout=2)

wall = time.time() - t0
peak_rss = state['peak']
stats = {
    'cmd': cmd,
    'exit_code': rc,
    'wall_seconds': round(wall, 2),
    'peak_tree_rss_bytes_sampled': peak_rss * 1024,
    'peak_tree_rss_gib_sampled': round(peak_rss / 1048576, 3),
}
with open(out_path, 'w') as f:
    json.dump(stats, f, indent=2)
print(f"MEASURE exit={rc} wall={wall:.2f}s peak_tree_rss_gib={stats['peak_tree_rss_gib_sampled']}", flush=True)
sys.exit(0)
