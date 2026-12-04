import socket

SOCKET_PATH = "/run/jezsolar-camera-manual.sock"


def ask(command):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(40)
        connection.connect(SOCKET_PATH)
        connection.sendall(command.encode("ascii") + b"\n")
        with connection.makefile("rb") as reply:
            return reply.readline(32).decode("ascii").strip()
