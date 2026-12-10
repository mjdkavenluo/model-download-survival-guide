# 大模型下载避坑指南

> 一份用 62GB 流量和十几个小时踩出来的 HF 大文件下载实战记录。从官方源龟速、账号限流卡死，到 16 线程提速 250 倍、字节级哈希验货——每一步都是真实踩坑后的解法。

## 为什么写这个

你可能遇到过：

- 官方源几十 KB/s，一个 70B 模型要下到天荒地老
- 切了国内镜像，结果弹出 "egress 超额" 警告，速度掉到 0.06 MB/s 甚至彻底卡死
- 换源发现没有同一份模型，之前下的几十 GB 全作废
- 进度显示 100%，合并出来却发现文件损坏，排查半天找不到原因

这些坑牛马全踩过一遍，还多踩了两个（分片目录撞名、假进度）。这份指南把每个坑的**现场、根因、解法**都写清楚了。

## 内容清单

| 文件 | 内容 |
|---|---|
| [`docs/download-survival-guide.html`](docs/download-survival-guide.html) | 完整图文指南：6 个坑的现场与解法、验货流程、量化选型速查表。单文件 HTML，双击即开 |
| [`scripts/hf_multipart_downloader.py`](scripts/hf_multipart_downloader.py) | 实战淬炼的通用多线程下载器：HTTP 206 分片、断点续传、逐片校验、拒绝合并残片 |

## 六个坑，一句话版

1. **abliterated 不是模型名**，是一类模型的标签——先定具体模型 ID 再动手
2. **官方源必须切镜像**——`HF_ENDPOINT=https://hf-mirror.com`，新版工具用 `hf download`
3. **账号级限流换镜像也绕不开**——根源是 HF 官方配额，用 HTTP 206 分片并发提速（实测 250 倍）
4. **Windows 路径要用 `D:/`**——原生 Python 不认 Git Bash 的 `/d/` 格式
5. **分片目录不能靠文件名切片**——两个分卷会撞名，数据串卷合并出错误大小的文件
6. **进度 100% 可能是假象**——合并前逐片校验，任何一片不符就拒绝合并

最后一关永远是 **SHA256 对比官方 LFS oid**——文件大小对上只能说明没截断，哈希一致才证明字节级无损。

## 脚本用法

```bash
# 1. 先查文件精确字节数
curl -s "https://hf-mirror.com/api/models/<user>/<repo>/tree/main?recursive=true" \
  | python -c "import sys,json;[print(f['size']) for f in json.load(sys.stdin) if f.get('path')=='<file.gguf>']"

# 2. 16 线程下载（--out 用 Windows 原生路径）
export HF_ENDPOINT=https://hf-mirror.com
python scripts/hf_multipart_downloader.py \
  --url "https://hf-mirror.com/<user>/<repo>/resolve/main/<file.gguf>" \
  --total 5851113056 \
  --out "D:\models\model.gguf" \
  --threads 16

# 3. 验货
sha256sum "D:\models\model.gguf"
```

中断后重跑同一条命令自动续传，已完成的分片直接跳过。

## 实战战绩

| 模型 | 大小 | 结果 |
|---|---|---|
| Qwen3-8B abliterated Q5_K_M | 5.85 GB | SHA256 一致 ✅ |
| Llama-3.1-8B abliterated Q5_K_M | 5.73 GB | SHA256 一致 ✅ |
| Llama-3.3-70B abliterated Q5_K_M | 39.99 + 9.96 GB | 两分卷 SHA256 均一致 ✅ |

其中 70B 的分卷1 曾因旧脚本残留导致 part00 多了 286MB，被逐片校验拦截；用 Range 请求按精确字节区间定点重下 2GB 后修复，其余 38GB 全部保留。

## 合规声明

- abliterated 类模型的定位是**研究拒绝机制与测试护栏**，不是 unrestricted 聊天机器人。
- 权重开放不等于无限制使用，各模型 license 不同（Apache-2.0 / Llama 社区协议等），请遵守许可条款。
- 模型用途的合规性由使用者自行承担。本仓库仅分享下载技术，不提供任何模型权重。

## License

[MIT](LICENSE)
