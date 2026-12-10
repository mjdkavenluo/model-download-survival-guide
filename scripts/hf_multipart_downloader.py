#!/usr/bin/env python3
"""
HF / hf-mirror 多线程分片下载器（支持断点续传 + 逐片校验）

实战背景：HF 账号级出口流量超额后，单连接会被限流到 0.06MB/s 甚至卡死。
本脚本用 HTTP Range 请求把文件切成 N 段并发下载，实测可从近乎停滞提速到 15MB/s。

用法：
  set HF_ENDPOINT=https://hf-mirror.com   (Windows)
  export HF_ENDPOINT=https://hf-mirror.com (Linux/Mac)

  python hf_multipart_downloader.py \
    --url "https://hf-mirror.com/<user>/<repo>/resolve/main/<file.gguf>" \
    --total 5851113056 \
    --out "D:\\models\\model.gguf" \
    --threads 16

获取 --total（精确字节数）：
  curl -s "https://hf-mirror.com/api/models/<user>/<repo>/tree/main?recursive=true" \
    | python -c "import sys,json; [print(f['size']) for f in json.load(sys.stdin) if f.get('path')=='<file.gguf>']"

关键设计（都是踩坑换来的）：
  1. 分片目录用独立 key，绝不能用文件名切片生成——两个分卷会撞名导致数据串卷。
  2. 每个分片下载后校验精确大小，任何一片不符就拒绝合并，绝不产生残缺文件。
  3. 重新运行时自动续传：已存在且大小达标的分片直接跳过。
  4. Windows 下路径用原生 D:/ 格式，不要用 Git Bash 的 /d/ 格式。
"""

import argparse
import os
import sys
import threading
import time
import urllib.request


def log(msg, logfile):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
    print(line, flush=True)
    if logfile:
        with open(logfile, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def download(url, total, out, threads, logfile):
    basedir = os.path.dirname(os.path.abspath(out))
    # 关键：分片目录名基于输出文件名 + 全程固定，多文件各用不同 --out 即可隔离
    keyname = os.path.basename(out).replace(".", "_")
    partdir = os.path.join(basedir, "_parts_" + keyname)
    os.makedirs(partdir, exist_ok=True)

    chunk = (total + threads - 1) // threads
    progress = [0] * threads
    errors = [None] * threads
    lock = threading.Lock()

    def worker(i):
        start = i * chunk
        end = min((i + 1) * chunk - 1, total - 1)
        seg_total = end - start + 1
        part = os.path.join(partdir, "part%02d" % i)
        existing = os.path.getsize(part) if os.path.exists(part) else 0
        with lock:
            progress[i] = existing
        if existing >= seg_total:
            return  # 该片已完成，续传跳过
        offset = start + existing
        req = urllib.request.Request(url, headers={
            "Range": "bytes=%d-%d" % (offset, end),
            "User-Agent": "Mozilla/5.0",
        })
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    if resp.status not in (200, 206):
                        raise RuntimeError("HTTP %d" % resp.status)
                    mode = "ab" if existing > 0 else "wb"
                    with open(part, mode) as f:
                        while True:
                            buf = resp.read(1024 * 1024)
                            if not buf:
                                break
                            f.write(buf)
                            with lock:
                                progress[i] = existing + f.tell()
                with lock:
                    progress[i] = seg_total
                return
            except Exception as e:
                errors[i] = repr(e)
                time.sleep(2 * (attempt + 1))
        # 三次重试仍失败，把当前大小记进错误里，便于后续判断
        cur = os.path.getsize(part) if os.path.exists(part) else 0
        errors[i] = "未完成 size=%d want=%d %s" % (cur, seg_total, errors[i])

    log("启动 %d 线程下载，目标 %.2f GB" % (threads, total / 1e9), logfile)
    ts = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(threads)]
    for t in ts:
        t.start()

    last = 0
    while any(t.is_alive() for t in ts):
        time.sleep(5)
        now = time.time()
        if now - last >= 30:
            with lock:
                done = sum(min(progress[i], (min((i + 1) * chunk - 1, total - 1) - i * chunk + 1))
                           for i in range(threads))
                active = sum(1 for t in ts if t.is_alive())
            log("已下载 %.2f/%.2f GB (%.1f%%) 活跃线程 %d"
                % (done / 1e9, total / 1e9, done / total * 100, active), logfile)
            last = now
    for t in ts:
        t.join()

    # 关键：合并前逐片精确校验，任何一片不符都拒绝合并
    bad = []
    for i in range(threads):
        start = i * chunk
        end = min((i + 1) * chunk - 1, total - 1)
        seg_total = end - start + 1
        part = os.path.join(partdir, "part%02d" % i)
        sz = os.path.getsize(part) if os.path.exists(part) else 0
        if sz != seg_total:
            bad.append((i, sz, seg_total))
    if bad:
        log("分片不完整，拒绝合并: %s" % bad[:5], logfile)
        log("修复建议：删掉异常分片后重跑本脚本，会自动续传", logfile)
        return False

    with open(out, "wb") as f:
        for i in range(threads):
            with open(os.path.join(partdir, "part%02d" % i), "rb") as pf:
                while True:
                    buf = pf.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    f.write(buf)
    final = os.path.getsize(out)
    ok = final == total
    log("合并 %d/%d %s" % (final, total, "OK" if ok else "大小不符"), logfile)
    if ok:
        log("下一步：sha256sum 对比官方 LFS oid（下载缓存临时文件名中的哈希段）", logfile)
    return ok


def main():
    ap = argparse.ArgumentParser(description="HF 多线程分片下载器")
    ap.add_argument("--url", required=True, help="resolve/main 直链（走 hf-mirror 时替换域名）")
    ap.add_argument("--total", type=int, required=True, help="文件精确字节数")
    ap.add_argument("--out", required=True, help="输出绝对路径，Windows 用 D:/ 格式")
    ap.add_argument("--threads", type=int, default=16, help="并发线程数，默认 16")
    ap.add_argument("--log", default=None, help="日志文件路径（可选）")
    args = ap.parse_args()

    if not os.path.isabs(args.out):
        log("错误：--out 必须是绝对路径", args.log)
        sys.exit(1)
    ok = download(args.url, args.total, args.out, args.threads, args.log)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
