"""Exercise the installed PyAV TLS transport with a dummy token on loopback."""

import socket
import ssl
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import av
import certifi


def probe(directory, expected_host, trusted):
    ca = directory / "ca.crt" if trusted else certifi.where()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(directory / "server.crt", directory / "server.key")
    marker = b"Z" * 1330
    with socket.socket() as listener, ThreadPoolExecutor(1) as pool:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        listener.settimeout(5)

        def serve():
            sock, _ = listener.accept()
            with sock:
                sock.settimeout(4)
                try:
                    with ctx.wrap_socket(sock, server_side=True) as conn:
                        request = b""
                        while b"\r\n\r\n" not in request and len(request) < 8192:
                            chunk = conn.recv(8192)
                            if not chunk:
                                break
                            request += chunk
                        if request:
                            conn.sendall(
                                b"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n\r\n"
                            )
                        return request
                except (ssl.SSLError, ConnectionResetError):
                    return b""

        result = pool.submit(serve)
        url = (
            f"rtsps://127.0.0.1:{port}/v1/devices/mock/stream?token=" + marker.decode()
        )
        try:
            with av.open(
                url,
                format="rtsp",
                options={
                    "rtsp_transport": "tcp",
                    "allowed_media_types": "video",
                    "tls_verify": "1",
                    "ca_file": str(ca),
                },
                timeout=(3, 3),
            ):
                raise RuntimeError("Unexpected stream")
        except (av.error.FFmpegError, OSError):
            pass
        data = result.result()
        if trusted and expected_host:
            if not data.startswith(b"OPTIONS ") or b"?token=" + marker not in data:
                raise RuntimeError("Trusted RTSP exchange failed or token truncated")
        elif data:
            raise RuntimeError("TLS validation failed to protect the RTSP request")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)

        def run(args):
            subprocess.run(
                ["openssl", *args.split()], cwd=tmp, check=True, capture_output=True
            )

        run(
            "req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -subj /CN=TestCA -days 1"
        )
        run(
            "req -new -newkey rsa:2048 -nodes -keyout server.key -out server.req -subj /CN=localhost"
        )
        for correct, san in [(True, "IP:127.0.0.1"), (False, "DNS:wrong.invalid")]:
            (directory / "ext").write_text(
                f"subjectAltName={san}\nextendedKeyUsage=serverAuth\n"
            )
            run(
                "x509 -req -in server.req -CA ca.crt -CAkey ca.key -CAcreateserial -out server.crt -days 1 -extfile ext"
            )
            probe(directory, correct, True)
            if correct:
                probe(directory, True, False)
    print("RTSPS checks passed for long tokens, untrusted issuers and wrong hostnames")


if __name__ == "__main__":
    main()
