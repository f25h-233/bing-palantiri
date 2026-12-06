"""抓取黑名单：这些站点有强反爬或需登录，抓了也拿不到正文。"""

BLACKLIST = [
    "zhihu.com",
    "zhuanlan.zhihu.com",
    "xiaohongshu.com",
    "xhscdn.com",
    "weibo.com",
    "weixin.qq.com",
    "mp.weixin.qq.com",
    "douyin.com",
    "tiktok.com",
    "bilibili.com",
    "csdn.net",
    "blog.csdn.net",
]


def is_blacklisted(url: str) -> bool:
    from urllib.parse import urlparse

    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    return any(host == d or host.endswith("." + d) for d in BLACKLIST)
