#!/usr/bin/env python3
"""包内指针自检脚本（纯标准库，Python 3.8+）。

扫描 skill 包内所有 Markdown 文件，检查引用的相对路径（references/...、assets/...、scripts/...、examples/...、SKILL.md、使用说明.md）是否真实存在。
用法：python3 scripts/pointer_check.py <skill_root_dir>
全部存在返回退出码 0；存在断链则列出文件、行号、断链路径并返回非 0。
"""
import os
import re
import sys

# 匹配包内相对路径引用（忽略通配符、占位符、工作区输出路径如 04-题库/、配置/）
PTR_RE = re.compile(
    r'(?<![A-Za-z0-9_/.-])'
    r'((?:references|assets|scripts|examples)/[^\s`\'")>\]，。；：、]+|'
    r'SKILL\.md|使用说明\.md)'
)


def is_placeholder(p):
    return any(ch in p for ch in ('*', '<', '>', '{', '}', '…', '...'))


def check_dir(root):
    root = os.path.abspath(root)
    md_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith('.') and d != 'examples']
        for fn in sorted(filenames):
            if fn.endswith('.md'):
                md_files.append(os.path.join(dirpath, fn))

    broken = []
    checked = 0
    for fpath in md_files:
        rel_src = os.path.relpath(fpath, root)
        with open(fpath, encoding='utf-8') as f:
            for lineno, line in enumerate(f, 1):
                for m in PTR_RE.finditer(line):
                    raw = m.group(1).rstrip('.,;:!?')
                    if is_placeholder(raw):
                        continue
                    # 去掉行号锚点 #L... 或章节锚点 #...
                    target = raw.split('#', 1)[0]
                    if not target:
                        continue
                    checked += 1
                    full = os.path.join(root, target)
                    if not os.path.exists(full):
                        broken.append((rel_src, lineno, target))

    print(f'pointer_check: 扫描 {len(md_files)} 个 Markdown 文件，核验 {checked} 处包内指针')
    if broken:
        for src, ln, tgt in broken:
            print(f'  [断链] {src}:{ln} -> {tgt}')
        print(f'失败：发现 {len(broken)} 处断链')
        return 1
    print('通过：0 处断链')
    return 0


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
    sys.exit(check_dir(root))


if __name__ == '__main__':
    main()
