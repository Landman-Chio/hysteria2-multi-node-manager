#!/usr/bin/env python3
"""TLS certificate and private-key validation helpers for HY2 Manager."""
import datetime
import shutil
import subprocess
import socket
import re
from pathlib import Path


def _openssl(args, *, input_data=None, text_output=True):
    binary = shutil.which("openssl")
    if not binary:
        raise RuntimeError("未找到 openssl；请先安装 OpenSSL 后再检查证书")
    try:
        return subprocess.run(
            [binary, *args], input=input_data, capture_output=True,
            text=(text_output if input_data is None else False), timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("执行 OpenSSL 失败：" + str(exc)) from exc


def _output(result, action):
    if result.returncode:
        detail = result.stderr or result.stdout or "未知错误"
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        raise ValueError(action + "失败：" + str(detail).strip())
    return result.stdout


def inspect_certificate_pair(cert_path, key_path, domain, metadata_only=False):
    """Validate certificate dates, hostname and public/private key correspondence."""
    cert = Path(str(cert_path)).expanduser()
    key = Path(str(key_path)).expanduser()
    if not cert.is_absolute() or not key.is_absolute():
        raise ValueError("证书和私钥必须使用绝对路径")
    if not cert.is_file() or not key.is_file():
        raise ValueError("证书或私钥文件不存在，或不可读取")
    if not domain or not isinstance(domain, str):
        raise ValueError("节点域名不能为空")

    details = _output(_openssl([
        "x509", "-in", str(cert), "-noout", "-subject", "-issuer",
        "-startdate", "-enddate",
    ]), "读取证书")
    fields = {}
    for line in details.splitlines():
        if "=" in line:
            name, value = line.split("=", 1)
            fields[name.strip()] = value.strip()

    def parse_date(value, label):
        try:
            return datetime.datetime.strptime(value, "%b %d %H:%M:%S %Y %Z").replace(
                tzinfo=datetime.timezone.utc
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("无法解析证书" + label + "时间") from exc

    now = datetime.datetime.now(datetime.timezone.utc)
    not_before = parse_date(fields.get("notBefore"), "生效")
    not_after = parse_date(fields.get("notAfter"), "到期")
    if now < not_before:
        raise ValueError("证书尚未生效：" + fields.get("notBefore", ""))
    if now >= not_after:
        raise ValueError("证书已过期：" + fields.get("notAfter", ""))

    host_check = _openssl([
        "x509", "-in", str(cert), "-noout", "-checkhost", domain,
    ])
    _output(host_check, "证书域名匹配检查")

    cert_public_pem = _output(_openssl([
        "x509", "-in", str(cert), "-pubkey", "-noout",
    ]), "读取证书公钥")
    cert_public_der = _output(_openssl(
        ["pkey", "-pubin", "-outform", "DER"],
        input_data=cert_public_pem.encode("ascii"),
    ), "解析证书公钥")
    key_public_der = _output(_openssl([
        "pkey", "-in", str(key), "-pubout", "-outform", "DER",
    ], text_output=False), "读取私钥公钥")
    if cert_public_der != key_public_der:
        raise ValueError("证书与私钥不匹配")

    return {
        "status": "valid",
        "subject": fields.get("subject", ""),
        "issuer": fields.get("issuer", ""),
        "not_before": fields.get("notBefore", ""),
        "not_after": fields.get("notAfter", ""),
        "days_left": max(0, (not_after - now).days),
        "domain": domain,
    }



def validate_acme_inputs(domain, email):
    """Normalize and validate an HTTP-01 certificate request."""
    if not isinstance(domain, str) or not isinstance(email, str):
        raise ValueError("域名和邮箱必须是文本")
    domain = domain.strip().rstrip(".").lower()
    email = email.strip()
    try:
        ascii_domain = domain.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("域名格式无效") from exc
    if len(ascii_domain) > 253 or not re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59}[a-z0-9])",
        ascii_domain,
    ):
        raise ValueError("域名格式无效；请输入完整主机名，例如 node.example.com")
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("联系邮箱格式无效")
    return ascii_domain, email


def acme_preflight(domain, email, *, check_port=True, resolver=None, socket_factory=None):
    """Check DNS and local TCP/80 availability without changing host services."""
    domain, email = validate_acme_inputs(domain, email)
    resolver = resolver or socket.getaddrinfo
    try:
        answers = resolver(domain, 80, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise RuntimeError("域名 DNS 解析失败；请先添加 A/AAAA 记录并等待生效：" + str(exc)) from exc
    addresses = sorted({item[4][0] for item in answers if item and item[4]})
    if not addresses:
        raise RuntimeError("域名没有可用的 A/AAAA 解析记录")
    if check_port:
        factory = socket_factory or socket.socket
        probe = factory(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("0.0.0.0", 80))
        except OSError as exc:
            raise RuntimeError("本机 TCP 80 端口不可用或已被占用；未停止任何现有服务。请释放 80 端口后重试，或等待 Webroot/DNS-01 支持") from exc
        finally:
            probe.close()
    return {"domain": domain, "email": email, "addresses": addresses,
            "http01_ready_local": bool(check_port),
            "warning": "本机预检无法证明公网 TCP 80 可达；请确认域名解析到本 VPS，且云安全组/防火墙放行 TCP 80。"}


def issue_acme_certificate(domain, email, *, certbot=None, runner=None,
                           preflight=None, timeout=300):
    """Issue/renew a Let's Encrypt certificate using Certbot standalone HTTP-01."""
    domain, email = validate_acme_inputs(domain, email)
    certbot = certbot or shutil.which("certbot")
    if not certbot:
        raise RuntimeError("未找到 Certbot。请先在 VPS 安装 certbot（Debian/Ubuntu：apt install certbot）")
    (preflight or acme_preflight)(domain, email)
    runner = runner or subprocess.run
    command = [
        certbot, "certonly", "--standalone", "--preferred-challenges", "http",
        "--non-interactive", "--agree-tos", "--keep-until-expiring",
        "--email", email, "--cert-name", domain, "-d", domain,
    ]
    try:
        result = runner(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Certbot 执行失败或超时：" + str(exc)) from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "未知错误").strip()
        raise RuntimeError("Let's Encrypt 证书申请失败：" + detail[-1200:])
    live = Path("/etc/letsencrypt/live") / domain
    cert_path, key_path = live / "fullchain.pem", live / "privkey.pem"
    if not cert_path.is_file() or not key_path.is_file():
        raise RuntimeError("Certbot 返回成功，但未找到预期证书文件：" + str(live))
    inspect_certificate_pair(str(cert_path), str(key_path), domain)
    return {"domain": domain, "cert": str(cert_path), "key": str(key_path),
            "message": "证书已签发并通过域名、有效期和公私钥匹配验证"}



def issue_acme_certificate_dns01(domain, email, api_token, *, certbot=None,
                                 runner=None, credentials_dir=Path("/etc/letsencrypt/hy2-cloudflare"),
                                 timeout=300, propagation_seconds=30):
    """Issue Cloudflare DNS-01 and persist credentials for unattended renewal."""
    import os
    import tempfile
    domain, email = validate_acme_inputs(domain, email)
    if not isinstance(api_token, str) or not re.fullmatch(r"[A-Za-z0-9_=-]{20,256}", api_token.strip()):
        raise ValueError("Cloudflare API Token 格式无效；请粘贴完整 Token，且不要包含空格")
    api_token = api_token.strip()
    if not isinstance(propagation_seconds, int) or not 10 <= propagation_seconds <= 300:
        raise ValueError("DNS 传播等待时间必须为 10-300 秒")
    certbot = certbot or shutil.which("certbot")
    if not certbot:
        raise RuntimeError("未找到 Certbot。请先安装 certbot 和 python3-certbot-dns-cloudflare")
    runner = runner or subprocess.run
    credentials_dir = Path(credentials_dir)
    credentials_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(credentials_dir, 0o700)
    credentials = credentials_dir / (domain + ".ini")
    fd, temporary = tempfile.mkstemp(prefix=".cloudflare-", dir=str(credentials_dir))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("dns_cloudflare_api_token = " + api_token + "\n")
        os.replace(temporary, credentials)
        os.chmod(credentials, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    command = [certbot, "certonly", "--authenticator", "dns-cloudflare",
        "--dns-cloudflare-credentials", str(credentials),
        "--dns-cloudflare-propagation-seconds", str(propagation_seconds),
        "--non-interactive", "--agree-tos", "--keep-until-expiring",
        "--email", email, "--cert-name", domain, "-d", domain]
    try:
        result = runner(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Certbot DNS-01 执行失败或超时：" + str(exc).replace(api_token, "[已隐藏]")) from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "未知错误").strip().replace(api_token, "[已隐藏]")
        raise RuntimeError("Let's Encrypt DNS-01 证书申请失败：" + detail[-1200:])
    live = Path("/etc/letsencrypt/live") / domain
    cert_path, key_path = live / "fullchain.pem", live / "privkey.pem"
    if not cert_path.is_file() or not key_path.is_file():
        raise RuntimeError("Certbot 返回成功，但未找到预期证书文件：" + str(live))
    inspect_certificate_pair(str(cert_path), str(key_path), domain)
    return {"domain": domain, "cert": str(cert_path), "key": str(key_path),
            "message": "DNS-01 证书已签发并通过域名、有效期和公私钥匹配验证"}
