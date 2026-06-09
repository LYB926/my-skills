#!/usr/bin/env python3
"""
fetch_pr.py — 拉取内网 Gitea 一个 Pull Request 的全部评审素材。

为什么需要它：内网 Gitea（如 code.qzcloud.com）走不通 WebFetch（socket 直接被关），
但 curl 能通。本脚本用 curl + Gitea API 把评审所需的一切落到本地，并且——这是关键——
不只是抓 diff，还把每个改动文件的 base 版与 head 版源码各下一份，供做"语义级比对"
（diff 会截断大文件、看不出函数是否真被调用、看不出 *_old.py 是不是快照、看不出
跨文件的调用链）。

用法：
    python3 fetch_pr.py <pr_url> [--out DIR] [--host URL]
    python3 fetch_pr.py --owner Large_model --repo PVMultiForecast_new --number 24

示例：
    python3 fetch_pr.py http://code.qzcloud.com/Large_model/PVMultiForecast_new/pulls/24

产物（默认 ./pr<N>-material/）：
    metadata.json   PR 元数据（标题/正文/状态/base.head sha/加减行/changed_files）
    commits.json    提交列表（含 message —— 常含"未测试/未评审/恶性bug"等成熟度信号）
    files.json      改动文件清单（status/additions/deletions）
    pr.diff         完整 unified diff
    base/<path>     每个改动文本文件的 base（合并目标）版源码
    head/<path>     每个改动文本文件的 head（PR）版源码
    SUMMARY.txt     人读摘要 + 可疑文件标记（*_old / *_backup / *.local.json / 非ASCII名）

退出码 0=成功；非 0=失败（stderr 有说明）。脚本只依赖 python3 stdlib + 系统 curl。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata

# 仅对这些扩展名下载 base/head 源码做比对；其余（.pth/.png/.npz/.tar.gz...）跳过，避免拖二进制
TEXT_EXTS = {
    '.py', '.md', '.txt', '.rst', '.cfg', '.ini', '.toml', '.json', '.jsonl',
    '.yaml', '.yml', '.sh', '.bash', '.zsh', '.sql', '.csv', '.tsv',
    '.js', '.ts', '.tsx', '.jsx', '.vue', '.css', '.scss', '.html',
    '.java', '.kt', '.go', '.rs', '.c', '.h', '.cpp', '.hpp', '.cc',
    '.ipynb', '.xml', '.gradle', '.properties', '.env', '.gitignore', '.dockerfile',
}
# 超过此大小（字节）的单文件 base/head 不下载，只靠 diff（防止把超大生成文件拉爆）
MAX_RAW_BYTES = 4_000_000


def curl(url: str, *, timeout: int = 30) -> bytes:
    """GET url via curl，返回 body 字节；HTTP 非 2xx 抛异常。需要文本的调用方自行 .decode()。"""
    # -f 让 4xx/5xx 返回非零；-sS 静默但保留错误；-L 跟随重定向
    proc = subprocess.run(
        ['curl', '-fsSL', '--connect-timeout', '10', '--max-time', str(timeout), url],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        raise RuntimeError(f'curl 失败 ({proc.returncode}) {url}\n{proc.stderr.decode("utf-8", "replace")}')
    return proc.stdout


def curl_json(url: str):
    return json.loads(curl(url).decode('utf-8', 'replace'))


def parse_pr_url(url: str):
    """从 .../<owner>/<repo>/pulls/<n> 解析出 (host, owner, repo, number)。"""
    m = re.match(r'(https?://[^/]+)/([^/]+)/([^/]+)/pulls/(\d+)', url.strip())
    if not m:
        raise ValueError(
            f'无法解析 PR URL: {url!r}\n'
            '期望形如 http://code.qzcloud.com/<owner>/<repo>/pulls/<number>'
        )
    return m.group(1), m.group(2), m.group(3), int(m.group(4))


def has_non_ascii(s: str) -> bool:
    return any(ord(c) > 127 for c in s)


def is_text_path(path: str) -> bool:
    _, ext = os.path.splitext(path.lower())
    return ext in TEXT_EXTS


def safe_join(root: str, rel: str) -> str:
    """把 repo 内相对路径安全拼到本地 root 下，挡掉 ../ 越权。"""
    dest = os.path.normpath(os.path.join(root, rel))
    if not dest.startswith(os.path.normpath(root) + os.sep):
        raise ValueError(f'非法路径: {rel}')
    return dest


def download_raw(host, owner, repo, shas, path, dest_root) -> str | None:
    """下载某文件在给定 commit 下的原始内容到 dest_root/path。

    shas 可以是单个 sha 或 sha 列表（按序尝试，第一个成功即用）——这对 base 很关键：
    PR 的 diff 是相对 **merge_base**（共同祖先）算的，而不是目标分支当前 tip；已合并 PR
    且 base 分支又前进/重构后，用 base 分支 tip 的 sha 取 raw 往往 404，必须回退到 merge_base。
    成功返回本地路径；全部失败或超大返回 None。
    """
    if isinstance(shas, str):
        shas = [shas]
    for sha in shas:
        if not sha:
            continue
        url = f'{host}/{owner}/{repo}/raw/commit/{sha}/{path}'
        try:
            body = curl(url)
        except RuntimeError:
            continue
        if len(body) > MAX_RAW_BYTES:
            return None
        dest = safe_join(dest_root, path)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, 'wb') as f:
            f.write(body)
        return dest
    return None


def flag_file(path: str, status: str) -> list[str]:
    """对单个改动文件给出"评审注意"标记（团队常见反模式）。"""
    flags = []
    base = os.path.basename(path).lower()
    if re.search(r'(_old|_backup|_bak|_copy|_v\d|\.bak)', base) and status == 'added':
        flags.append('疑似快照/副本文件(应靠 git 历史而非提交副本)')
    if base.endswith('.local.json') or '.local.' in base:
        flags.append('*.local.* 通常应 gitignore(勿提交机器特定配置)')
    if has_non_ascii(path):
        flags.append('路径含非ASCII字符(跨OS/CI 兼容风险)')
    if base in ('.ds_store', 'thumbs.db'):
        flags.append('系统垃圾文件')
    return flags


def main() -> int:
    ap = argparse.ArgumentParser(description='拉取内网 Gitea PR 的评审素材')
    ap.add_argument('url', nargs='?', help='PR 网页 URL（.../pulls/<n>）')
    ap.add_argument('--host', help='Gitea 根 URL，默认从 URL 推断')
    ap.add_argument('--owner')
    ap.add_argument('--repo')
    ap.add_argument('--number', type=int)
    ap.add_argument('--out', help='输出目录，默认 ./pr<N>-material')
    ap.add_argument('--no-raw', action='store_true', help='只抓 diff/元数据，不下载 base/head 源码')
    args = ap.parse_args()

    if args.url:
        host, owner, repo, number = parse_pr_url(args.url)
    elif args.owner and args.repo and args.number:
        host = args.host or 'http://code.qzcloud.com'
        owner, repo, number = args.owner, args.repo, args.number
    else:
        ap.error('需提供 PR URL，或同时给 --owner --repo --number')
        return 2
    if args.host:
        host = args.host.rstrip('/')

    out = args.out or f'pr{number}-material'
    os.makedirs(out, exist_ok=True)
    api = f'{host}/api/v1/repos/{owner}/{repo}'

    print(f'[fetch] {host}/{owner}/{repo} PR #{number} → {out}/', file=sys.stderr)

    # 1) 元数据
    try:
        meta = curl_json(f'{api}/pulls/{number}')
    except RuntimeError as e:
        print(f'[error] 取元数据失败：{e}', file=sys.stderr)
        return 1
    with open(os.path.join(out, 'metadata.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    base_sha = meta.get('base', {}).get('sha', '')
    head_sha = meta.get('head', {}).get('sha', '')
    base_ref = meta.get('base', {}).get('ref', '')
    head_ref = meta.get('head', {}).get('ref', '')
    # merge_base = diff 的真实比较基准（共同祖先）。下载 base 源码优先用它，再回退到 base 分支 tip。
    merge_base = meta.get('merge_base', '') or ''
    base_shas = [s for s in (merge_base, base_sha) if s]  # 按序尝试

    # 2) commits / 3) files —— 容错：失败不致命
    commits = []
    try:
        commits = curl_json(f'{api}/pulls/{number}/commits')
        with open(os.path.join(out, 'commits.json'), 'w', encoding='utf-8') as f:
            json.dump(commits, f, ensure_ascii=False, indent=2)
    except RuntimeError as e:
        print(f'[warn] commits 取失败：{e}', file=sys.stderr)

    files = []
    try:
        files = curl_json(f'{api}/pulls/{number}/files')
        with open(os.path.join(out, 'files.json'), 'w', encoding='utf-8') as f:
            json.dump(files, f, ensure_ascii=False, indent=2)
    except RuntimeError as e:
        print(f'[warn] files 取失败：{e}', file=sys.stderr)

    # 4) 完整 diff（用网页路由 .diff，不是 api）
    try:
        diff = curl(f'{host}/{owner}/{repo}/pulls/{number}.diff')
        with open(os.path.join(out, 'pr.diff'), 'wb') as f:
            f.write(diff)
    except RuntimeError as e:
        print(f'[warn] diff 取失败：{e}', file=sys.stderr)

    # 5) base/head 源码比对树
    raw_downloaded = 0
    raw_skipped = []
    missing_base = []   # (path, status)：该下 base 却没下到 → 无法做语义比对，必须人工确认
    missing_head = []
    if not args.no_raw and files:
        for fobj in files:
            path = fobj.get('filename', '')
            status = fobj.get('status', '')
            if not path:
                continue
            if not is_text_path(path):
                raw_skipped.append((path, '非文本/二进制扩展名'))
                continue
            # added → 无 base（新增文件）；removed → 无 head（删除文件）；其余两版都下
            if status != 'added':
                if download_raw(host, owner, repo, base_shas, path, os.path.join(out, 'base')):
                    raw_downloaded += 1
                else:
                    missing_base.append((path, status))
            if status != 'removed':
                if download_raw(host, owner, repo, head_sha, path, os.path.join(out, 'head')):
                    raw_downloaded += 1
                else:
                    missing_head.append((path, status))

    # 6) 人读摘要
    lines = []
    lines.append(f'PR #{number}  {host}/{owner}/{repo}')
    lines.append(f'标题   : {meta.get("title","")}')
    lines.append(f'作者   : {meta.get("user",{}).get("login","")}')
    lines.append(f'状态   : {meta.get("state","")} | draft={meta.get("draft")} | merged={meta.get("merged")} | mergeable={meta.get("mergeable")}')
    lines.append(f'分支   : {head_ref} ({head_sha[:10]})  →  {base_ref} ({base_sha[:10]})')
    lines.append(f'规模   : {meta.get("changed_files","?")} 文件 | +{meta.get("additions","?")} / -{meta.get("deletions","?")}')
    lines.append(f'评论   : comments={meta.get("comments")} review_comments={meta.get("review_comments")}')
    lines.append(f'创建   : {meta.get("created_at","")}    更新: {meta.get("updated_at","")}')
    lines.append('')
    lines.append('--- 正文(body) ---')
    lines.append((meta.get('body') or '(空)').strip())
    lines.append('')

    if commits:
        lines.append(f'--- commits ({len(commits)}) ---')
        for c in commits:
            msg = (c.get('commit', {}).get('message', '') or '').splitlines()[0] if c.get('commit') else ''
            date = c.get('commit', {}).get('author', {}).get('date', '')[:19]
            lines.append(f'  {c.get("sha","")[:10]}  {date}  {msg}')
        # 成熟度信号扫描
        joined = ' '.join((c.get('commit', {}).get('message', '') or '') for c in commits)
        signals = [w for w in ('未测试', '未评审', '未验证', '精度效果未知', '恶性bug', '恶性 bug',
                               'WIP', 'wip', 'TODO', 'hack', 'temp', 'revert', '回滚', '临时')
                   if w in joined]
        if signals:
            lines.append(f'  ⚠ 成熟度信号: {", ".join(sorted(set(signals)))}')
        lines.append('')

    if files:
        lines.append(f'--- 改动文件 ({len(files)}) ---')
        flagged = []
        for fobj in files:
            path = fobj.get('filename', '')
            status = fobj.get('status', '')
            add = fobj.get('additions', 0)
            dele = fobj.get('deletions', 0)
            lines.append(f'  {status:9s} +{add:<6d} -{dele:<6d} {path}')
            ff = flag_file(path, status)
            if ff:
                flagged.append((path, ff))
        if flagged:
            lines.append('')
            lines.append('--- ⚠ 需注意的文件 ---')
            for path, ff in flagged:
                for note in ff:
                    lines.append(f'  [{path}] {note}')
        lines.append('')

    lines.append(f'--- base/head 源码 ---')
    lines.append(f'  base 比较基准: merge_base={merge_base[:10] or "(无,回退base tip)"}  base分支tip={base_sha[:10]}')
    lines.append(f'  已下载 {raw_downloaded} 份（base/ 与 head/ 下，可直接 diff 做语义比对）')
    if raw_skipped:
        lines.append(f'  跳过 {len(raw_skipped)} 个非文本/二进制文件')
    if missing_base:
        lines.append(f'  ⚠ 缺失 base 版 {len(missing_base)} 个（该文件无法做语义比对，需人工确认是否真改动）:')
        for path, status in missing_base:
            lines.append(f'      [{status}] {path}')
    if missing_head:
        lines.append(f'  ⚠ 缺失 head 版 {len(missing_head)} 个:')
        for path, status in missing_head:
            lines.append(f'      [{status}] {path}')
    lines.append('')
    lines.append('下一步建议：')
    lines.append(f'  - 通读 {out}/pr.diff')
    lines.append(f'  - 对关键文件做语义比对：diff -u {out}/base/<f> {out}/head/<f>')
    lines.append(f'  - 验证每个疑似 bug 的真实调用链后再写进评审（勿仅凭 diff 表面下结论）')

    summary = '\n'.join(lines)
    with open(os.path.join(out, 'SUMMARY.txt'), 'w', encoding='utf-8') as f:
        f.write(summary + '\n')
    print(summary)
    return 0


if __name__ == '__main__':
    sys.exit(main())
