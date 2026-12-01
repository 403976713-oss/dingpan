# -*- coding: utf-8 -*-
"""受控 HTTPS 请求：白名单 + 连接复用 + 大小上限。

为什么单独抽出来：
  1. 安全：只允许程序已知的行情/搜索域名，任何拼接错误、被污染的 URL
     都到不了网络；只走 HTTPS，证书校验交给系统默认 SSL 上下文。
  2. 速度：urllib 每次请求都会重新 DNS + TLS 握手；行情每 5 秒一次，
     握手成本比业务请求本身还高。这里按 host 复用 keep-alive 连接，
     后续请求省掉握手。
  3. 稳健：响应大小有上限；连接坏掉时自动丢弃并重建，调用方无感。
"""
import http.client
import ssl
import threading
import urllib.parse

# 只放行程序真正用到的 HTTPS 主机。要加新源时在这里登记。
ALLOWED_HOSTS = {
    "hq.sinajs.cn",
    "push2.eastmoney.com",
    "qt.gtimg.cn",
    "web.ifzq.gtimg.cn",
    "searchapi.eastmoney.com",
    "smartbox.gtimg.cn",
}

_POOL = {}          # host -> HTTPSConnection（keep-alive）
_LOCKS = {}         # host -> Lock（同一 host 串行，不同 host 可并行）
_LOCKS_GUARD = threading.Lock()
_SSL_CTX = ssl.create_default_context()


def _lock_for(host):
    with _LOCKS_GUARD:
        lk = _LOCKS.get(host)
        if lk is None:
            lk = threading.Lock()
            _LOCKS[host] = lk
        return lk


def close_all():
    """关掉复用连接（程序退出/测试收尾用）。"""
    with _LOCKS_GUARD:
        conns = list(_POOL.values())
        _POOL.clear()
    for c in conns:
        try:
            c.close()
        except Exception:
            pass


def get(url, headers=None, timeout=6, max_bytes=2 * 1024 * 1024):
    """GET 一个白名单 HTTPS URL，返回 bytes。失败抛异常。

    URL 必须是 https 且 host 在 ALLOWED_HOSTS 里；路径/查询原样发送。
    同一 host 的请求串行复用一条连接，坏连接自动重建后重试一次。
    """
    parts = urllib.parse.urlsplit(str(url or ""))
    if parts.scheme != "https":
        raise ValueError("只允许 HTTPS")
    host = (parts.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise ValueError(f"非白名单主机：{host}")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    hdrs = dict(headers or {})
    # http.client 会补 Host；UA 由调用方给。禁止调用方塞 Connection: close
    hdrs.pop("Connection", None)
    lock = _lock_for(host)
    with lock:
        for attempt in (0, 1):
            conn = _POOL.get(host)
            if conn is None:
                conn = http.client.HTTPSConnection(
                    host, timeout=timeout, context=_SSL_CTX)
                _POOL[host] = conn
            conn.timeout = timeout
            try:
                conn.request("GET", path, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read(max_bytes + 1)
                if resp.status >= 400:
                    raise OSError(f"HTTP {resp.status}")
                if len(raw) > max_bytes:
                    raise ValueError("响应过大")
                if resp.will_close:
                    # 服务端要求关闭：移出池，下次重建
                    try:
                        conn.close()
                    except Exception:
                        pass
                    if _POOL.get(host) is conn:
                        _POOL.pop(host, None)
                return raw
            except (http.client.BadStatusLine, http.client.RemoteDisconnected,
                    ConnectionResetError, BrokenPipeError):
                # keep-alive 连接可能已被服务端掐掉：丢弃重建，只重试一次
                try:
                    conn.close()
                except Exception:
                    pass
                if _POOL.get(host) is conn:
                    _POOL.pop(host, None)
                if attempt == 0:
                    continue
                raise
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                if _POOL.get(host) is conn:
                    _POOL.pop(host, None)
                raise
    raise RuntimeError("unreachable")
