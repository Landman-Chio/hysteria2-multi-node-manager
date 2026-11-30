#!/usr/bin/env python3
"""TLS certificate and private-key validation helpers for HY2 Manager."""
import datetime
import shutil
import subprocess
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
