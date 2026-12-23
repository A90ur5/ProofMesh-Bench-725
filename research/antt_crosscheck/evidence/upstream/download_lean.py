import concurrent.futures, os, subprocess, time, hashlib, sys

BASE = '/tmp/proofmesh-725-issue55-upstream-k32f'
CHUNK_DIR = f'{BASE}/lean_chunks'
os.makedirs(CHUNK_DIR, exist_ok=True)
URL = 'https://github.com/leanprover/lean4/releases/download/v4.35.0/lean-4.35.0-linux.tar.zst'
SIZE = 594481375
EXPECTED_SHA = '7289597a44543246c9227b8cae501767e095ce17f6d448b95fc4a8dc97268f6d'
CHUNK = 4 * 1024 * 1024

signed = None
for att in range(8):
    r = subprocess.run(['curl', '-4', '-sSI', '-H', 'Accept: application/octet-stream', '--connect-timeout', '8', '--max-time', '20',
                        'https://api.github.com/repos/leanprover/lean4/releases/assets/634574462'], text=True, capture_output=True)
    for line in r.stdout.splitlines():
        if line.lower().startswith('location:'):
            signed = line.split(':', 1)[1].strip()
    if signed:
        break
    time.sleep(2)
print('Got signed URL:', bool(signed), (signed.split('/')[2] if signed else 'NONE'), flush=True)

ranges = []
off = 0
while off < SIZE:
    end = min(SIZE - 1, off + CHUNK - 1)
    ranges.append((off, end))
    off = end + 1

t0 = time.time()
def fetch(idx_se):
    i, (s, e) = idx_se
    path = f'{CHUNK_DIR}/part_{i:04d}'
    want = e - s + 1
    if os.path.exists(path) and os.path.getsize(path) == want:
        return i, True, 0.0
    t1 = time.time()
    for attempt in range(40):
        u = f'https://gh-proxy.com/{URL}' if (attempt % 5 != 4 and not os.environ.get('USE_DIRECT')) else URL
        subprocess.run(['curl', '-4', '-sSL', '--connect-timeout', '8', '--max-time', '120',
                        '-r', f'{s}-{e}', u, '-o', path + '.tmp'], check=False)
        if os.path.exists(path + '.tmp') and os.path.getsize(path + '.tmp') == want:
            os.rename(path + '.tmp', path)
            return i, True, time.time() - t1
        time.sleep(0.3)
    return i, False, time.time() - t1

done_bytes = sum(os.path.getsize(f'{CHUNK_DIR}/part_{i:04d}') for i in range(len(ranges))
                 if os.path.exists(f'{CHUNK_DIR}/part_{i:04d}') and os.path.getsize(f'{CHUNK_DIR}/part_{i:04d}') == (ranges[i][1]-ranges[i][0]+1))
with concurrent.futures.ThreadPoolExecutor(max_workers=32) as ex:
    futs = [ex.submit(fetch, (i, r)) for i, r in enumerate(ranges)]
    for fut in concurrent.futures.as_completed(futs):
        i, ok, dt = fut.result()
        if not ok:
            print(f'CHUNK {i} FAILED after retries!', flush=True)
            sys.exit(1)
        done_bytes += (ranges[i][1] - ranges[i][0] + 1)
        el = time.time() - t0
        print(f'[{el:6.1f}s] chunk {i}/{len(ranges)} ok ({dt:.1f}s); total ~{done_bytes/1e6:.1f}/{SIZE/1e6:.1f} MB', flush=True)

# Recompute exact done_bytes from disk to avoid double-count of pre-existing chunks
total_size = sum(os.path.getsize(f'{CHUNK_DIR}/part_{i:04d}') for i in range(len(ranges)))
assert total_size == SIZE, (total_size, SIZE)
out = f'{BASE}/lean-4.35.0-linux.tar.zst'
print('Assembling...', flush=True)
h = hashlib.sha256()
with open(out, 'wb') as w:
    for i in range(len(ranges)):
        p = f'{CHUNK_DIR}/part_{i:04d}'
        data = open(p, 'rb').read()
        h.update(data)
        w.write(data)
digest = h.hexdigest()
print(f'Assembled size={os.path.getsize(out)} sha256={digest}', flush=True)
assert digest == EXPECTED_SHA, f'SHA256 mismatch: {digest}'
print('LEAN_TAR_SHA256_OK', flush=True)
