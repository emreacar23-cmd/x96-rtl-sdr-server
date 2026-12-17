/*
 * X96 RTL-SDR on-demand proxy with ADS-B manager handoff.
 *
 * The manager grants exclusive RTL-SDR ownership over a persistent
 * Unix-domain socket before rtl_tcp is spawned. The socket remains open
 * for the whole SDR++ session; EOF also releases ownership if the proxy
 * exits unexpectedly.
 *
 * Build for Android/Termux:
 *   clang -O2 -Wall -Wextra -o sdr_proxy sdr_proxy.c
 */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define DEFAULT_MANAGER_SOCKET "/data/local/tmp/x96-rtl-sdr/control.sock"
#define MANAGER_TIMEOUT_MS 15000
#define MANAGER_LINE_MAX 256

static volatile sig_atomic_t stopping = 0;
static volatile sig_atomic_t active_child = -1;
static volatile sig_atomic_t listen_fd = -1;

static void on_signal(int sig) {
    (void)sig;
    stopping = 1;
    if (active_child > 0) kill((pid_t)active_child, SIGTERM);
    if (listen_fd >= 0) close((int)listen_fd);
}

static void sleep_100ms(void) {
    struct timespec ts = {0, 100000000L};
    nanosleep(&ts, NULL);
}

static int send_all(int fd, const unsigned char *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
#ifdef MSG_NOSIGNAL
        ssize_t n = send(fd, buf + off, len - off, MSG_NOSIGNAL);
#else
        ssize_t n = send(fd, buf + off, len - off, 0);
#endif
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static int send_manager_message(int fd, const char *message) {
    return send_all(fd, (const unsigned char *)message, strlen(message));
}

/*
 * Opens a manager session and requests exclusive SDR++ ownership.
 * The returned descriptor must remain open until manager_release().
 * A missing manager or any response other than exactly "OK" fails closed.
 */
static int manager_acquire(const char *socket_path) {
    int fd;
    struct sockaddr_un addr;
    struct pollfd pfd;
    char response[MANAGER_LINE_MAX];
    size_t used = 0;

    if (strlen(socket_path) >= sizeof(addr.sun_path)) {
        fprintf(stderr, "ERROR: manager socket path is too long\n");
        return -1;
    }

    fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        perror("manager socket");
        return -1;
    }

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", socket_path);

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        fprintf(stderr, "ERROR: cannot connect to ADS-B manager at %s: %s\n",
                socket_path, strerror(errno));
        close(fd);
        return -1;
    }

    if (send_manager_message(fd, "SDRPP_CONNECT\n") < 0) {
        perror("manager request");
        close(fd);
        return -1;
    }

    pfd.fd = fd;
    pfd.events = POLLIN;
    while (used < sizeof(response) - 1 && !stopping) {
        int pr = poll(&pfd, 1, MANAGER_TIMEOUT_MS);
        if (pr < 0 && errno == EINTR) continue;
        if (pr <= 0) {
            fprintf(stderr, "ERROR: ADS-B manager did not grant SDR ownership (timeout/error)\n");
            close(fd);
            return -1;
        }
        if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
            fprintf(stderr, "ERROR: ADS-B manager closed the handoff connection\n");
            close(fd);
            return -1;
        }
        if (pfd.revents & POLLIN) {
            ssize_t n = recv(fd, response + used, 1, 0);
            if (n <= 0) {
                fprintf(stderr, "ERROR: ADS-B manager closed the handoff connection\n");
                close(fd);
                return -1;
            }
            if (response[used++] == '\n') break;
        }
    }

    response[used] = '\0';
    if (stopping || strcmp(response, "OK\n") != 0) {
        fprintf(stderr, "SDR ownership denied by manager: %s",
                used ? response : "no response\n");
        close(fd);
        return -1;
    }

    fprintf(stderr, "ADS-B manager granted exclusive SDR++ ownership\n");
    return fd;
}

/* Notify the manager and close the persistent ownership lease. */
static void manager_release(int fd) {
    if (fd < 0) return;
    if (send_manager_message(fd, "SDRPP_DISCONNECT\n") < 0) {
        fprintf(stderr, "WARNING: could not send SDRPP_DISCONNECT; closing lease\n");
    }
    shutdown(fd, SHUT_RDWR);
    close(fd);
}

static int connect_backend(const char *host, int port) {
    struct sockaddr_in a;
    int tries;
    for (tries = 0; tries < 60 && !stopping; tries++) {
        int fd = socket(AF_INET, SOCK_STREAM, 0);
        if (fd >= 0) {
            memset(&a, 0, sizeof(a));
            a.sin_family = AF_INET;
            a.sin_port = htons((unsigned short)port);
            if (inet_pton(AF_INET, host, &a.sin_addr) == 1 &&
                connect(fd, (struct sockaddr *)&a, sizeof(a)) == 0) {
                return fd;
            }
            close(fd);
        }
        sleep_100ms();
    }
    return -1;
}

static void relay_session(int client, int backend) {
    unsigned char buf[65536];
    struct pollfd p[2];
    p[0].fd = client;  p[0].events = POLLIN;
    p[1].fd = backend; p[1].events = POLLIN;

    while (!stopping) {
        int r = poll(p, 2, 1000);
        if (r < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (r == 0) continue;

        for (int i = 0; i < 2; i++) {
            if (p[i].revents & (POLLIN | POLLHUP | POLLERR)) {
                int src = p[i].fd;
                int dst = p[1 - i].fd;
                ssize_t n = recv(src, buf, sizeof(buf), 0);
                if (n == 0) return;
                if (n < 0) {
                    if (errno == EINTR || errno == EAGAIN) continue;
                    return;
                }
                if (send_all(dst, buf, (size_t)n) < 0) return;
            }
        }
    }
}

int main(int argc, char **argv) {
    const char *rtl_tcp = argc > 1 ? argv[1] : NULL;
    int listen_port = argc > 2 ? atoi(argv[2]) : 1234;
    int backend_port = argc > 3 ? atoi(argv[3]) : 1235;
    const char *manager_socket = argc > 4 ? argv[4] : DEFAULT_MANAGER_SOCKET;
    int server, one = 1;
    struct sockaddr_in addr;

    if (!rtl_tcp || access(rtl_tcp, X_OK) != 0 ||
        listen_port < 1 || listen_port > 65535 ||
        backend_port < 1 || backend_port > 65535) {
        fprintf(stderr, "Usage: %s /absolute/path/rtl_tcp [listen_port] [backend_port] [manager_socket]\n", argv[0]);
        return 2;
    }

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);

    server = socket(AF_INET, SOCK_STREAM, 0);
    if (server < 0) { perror("socket"); return 1; }
    listen_fd = server;
    setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    addr.sin_port = htons((unsigned short)listen_port);

    if (bind(server, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        perror("bind"); close(server); return 1;
    }
    if (listen(server, 4) < 0) {
        perror("listen"); close(server); return 1;
    }

    fprintf(stderr, "sdr_proxy listening on 0.0.0.0:%d; manager handoff required; rtl_tcp backend port %d\n",
            listen_port, backend_port);

    while (!stopping) {
        struct sockaddr_in peer;
        socklen_t plen = sizeof(peer);
        int client = accept(server, (struct sockaddr *)&peer, &plen);
        int manager_fd;
        pid_t child;
        int backend;

        if (client < 0) {
            if (errno == EINTR) continue;
            if (stopping) break;
            perror("accept");
            continue;
        }

        char ip[INET_ADDRSTRLEN] = "?";
        inet_ntop(AF_INET, &peer.sin_addr, ip, sizeof(ip));
        fprintf(stderr, "client connected: %s\n", ip);

        /* Never claim the dongle unless the manager explicitly grants it. */
        manager_fd = manager_acquire(manager_socket);
        if (manager_fd < 0) {
            fprintf(stderr, "client rejected: SDR manager unavailable or ownership denied\n");
            close(client);
            continue;
        }

        if (stopping) {
            manager_release(manager_fd);
            close(client);
            break;
        }

        child = fork();
        if (child == 0) {
            char portbuf[16];
            close(server);
            close(client);
            close(manager_fd);
            snprintf(portbuf, sizeof(portbuf), "%d", backend_port);
            execl(rtl_tcp, rtl_tcp, "-a", "127.0.0.1", "-p", portbuf, (char *)NULL);
            perror("exec rtl_tcp");
            _exit(127);
        }
        if (child < 0) {
            perror("fork");
            manager_release(manager_fd);
            close(client);
            continue;
        }
        active_child = child;

        backend = connect_backend("127.0.0.1", backend_port);
        if (backend >= 0 && !stopping) {
            fprintf(stderr, "RTL-TCP backend ready; proxying client\n");
            relay_session(client, backend);
            close(backend);
        } else {
            fprintf(stderr, "ERROR: RTL-TCP backend did not start\n");
        }

        close(client);
        if (child > 0) {
            kill(child, SIGTERM);
            for (int i = 0; i < 20; i++) {
                pid_t w = waitpid(child, NULL, WNOHANG);
                if (w == child) { child = -1; break; }
                if (w < 0 && errno == EINTR) continue;
                sleep_100ms();
            }
            if (child > 0) {
                kill(child, SIGKILL);
                waitpid(child, NULL, 0);
            }
        }
        active_child = -1;
        manager_release(manager_fd);
        fprintf(stderr, "client session ended; RTL-TCP stopped; SDR ownership released\n");
    }

    close(server);
    listen_fd = -1;
    if (active_child > 0) kill((pid_t)active_child, SIGTERM);
    fprintf(stderr, "sdr_proxy stopped\n");
    return 0;
}
