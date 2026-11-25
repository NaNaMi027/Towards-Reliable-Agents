# 本地启动入口：直接绑定并保留可用端口的 socket，再交给 Uvicorn，避免先检测后绑定的竞争。
"""Bind once and pass the same socket to Uvicorn, avoiding port-check races."""
import argparse
import errno
import socket
import uvicorn


# 从指定端口向后尝试绑定，返回已占用的监听 socket；其他系统错误直接抛出。
def reserve_socket(port):
    if not 1024 <= port <= 65535:
        raise ValueError('Port must be between 1024 and 65535.')
    for candidate in range(port, 65536):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(('127.0.0.1', candidate))
            listener.listen(2048)
            listener.setblocking(False)
            return listener
        except OSError as exc:
            listener.close()
            if exc.errno != errno.EADDRINUSE and getattr(exc, 'winerror', None) != 10048:
                raise
    raise RuntimeError('No available port in requested range.')


# 解析命令行参数，并按用户选择分派执行任务。
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8787)
    args = parser.parse_args()
    with reserve_socket(args.port) as listener:
        port = listener.getsockname()[1]
        print(f'Evidence Desk: http://127.0.0.1:{port}', flush=True)
        server = uvicorn.Server(uvicorn.Config('app.main:app', host='127.0.0.1', port=port))
        server.run(sockets=[listener])


if __name__ == '__main__':
    main()
