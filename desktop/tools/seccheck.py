# -*- coding: utf-8 -*-
"""2026-10-22 对抗审查加固的功能验证：原子写 / 尺寸上限 / 路径穿越防护。"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)

import config_store as cs
import kline

# 1) 原子写 + 回读一致
cfg = cs.load()
assert cs.save(cfg) is True, "save 应返回 True"
assert not os.path.exists(cs.PATH + ".part"), "临时文件应已被 replace 掉"
cfg2 = cs.load()
assert cfg2["stocks"][0]["code"] == cfg["stocks"][0]["code"], "回读一致"

# 2) 尺寸上限防御：造假大文件应被拒读、回默认值。
#    用**临时文件**测，不碰真 config.json（2026-11-07 修）：以前直接写真 config，
#    一旦测试中断（断言挂/进程被杀），还原那行走不到，真配置就永久毁了 ——
#    用户手补代码就是这么丢的。临时路径 + finally 双保险。
import tempfile
_tmp = os.path.join(tempfile.gettempdir(), "seccheck_oversize.json")
with open(_tmp, "wb") as f:
    f.write(b"x" * (cs.CFG_MAX + 1))
_orig_path = cs.PATH
cs.PATH = _tmp
try:
    cfg3 = cs.load()
    assert cfg3["stocks"] == cs.DEFAULTS["stocks"], "超大配置应退回默认值"
finally:
    cs.PATH = _orig_path
    try:
        os.remove(_tmp)
    except OSError:
        pass

# 3) kline.cache_path 路径穿越防护
p = kline.cache_path("us/../../../evil")
base = os.path.basename(p)
assert "/" not in base and "\\" not in base, f"路径穿越防护失败：{p}"
assert base == "kline_usevil.json", f"清洗结果不对：{base}"   # 只留字母数字
assert kline.cache_path("usGOOG.OQ") == os.path.join(kline.DATA, "kline_usgoogoq.json")

print("cache_path traversal-safe:", p)
print("SECURITY_CHECKS_OK")
