#include "RemoteBridge.h"
#include "../../shared/metrics.hpp"
#ifndef RA_METRICS_ONLY
#include "../../harmony/entry/src/main/cpp/session.hpp"

#include <cstdlib>
#include <cstring>
#include <sys/stat.h>

namespace {
using namespace std;
using ra::require;

struct Parameters {
    ra::Args values;
    // Do not hold on to login secrets after the native call.
    ~Parameters() {
        for (auto& value : values) {
            volatile char* bytes = value.data();
            for (size_t i = 0; i < value.size(); ++i) bytes[i] = 0;
        }
    }
};

int port(const string& value, bool automatic = false) {
    require(!value.empty() && value.size() <= 5 &&
            value.find_first_not_of("0123456789") == string::npos, "无效端口");
    int n = stoi(value);
    require(n >= (automatic ? 0 : 1) && n <= 65535, "端口超出范围");
    return n;
}

string jsonQuoted(const string& input) {
    const char hex[] = "0123456789abcdef";
    string out = "\"";
    for (unsigned char c : input) {
        if (c < 32) {
            out += "\\u00";
            out += hex[c / 16];
            out += hex[c % 16];
        } else {
            if (c == '"' || c == '\\') out += '\\';
            out += c;
        }
    }
    return out + '"';
}

string listing(ra::Session& connection, const string& input) {
    using Sftp = unique_ptr<LIBSSH2_SFTP, decltype(&libssh2_sftp_shutdown)>;
    using Handle = unique_ptr<LIBSSH2_SFTP_HANDLE, decltype(&libssh2_sftp_close_handle)>;
    Sftp sftp(libssh2_sftp_init(connection.ssh), libssh2_sftp_shutdown);
    require(sftp != nullptr, "未开启 SFTP");
    char path[4096], name[4096];
    auto size = libssh2_sftp_realpath(sftp.get(), input.c_str(), path, sizeof(path));
    require(size > 0 && static_cast<size_t>(size) < sizeof(path), "无法解析远端目录");
    string base(path, size);
    Handle dir(libssh2_sftp_opendir(sftp.get(), base.c_str()), libssh2_sftp_close_handle);
    require(dir != nullptr, "无法读取远端目录");
    string result = "{\"path\":" + jsonQuoted(base) + ",\"items\":[";
    size_t count = 0;
    bool truncated = false;
    for (;;) {
        LIBSSH2_SFTP_ATTRIBUTES attrs{};
        auto n = libssh2_sftp_readdir(dir.get(), name, sizeof(name), &attrs);
        require(n >= 0, "目录读取失败");
        if (!n) break;
        if (count >= 2048 || result.size() >= 1024 * 1024) {
            truncated = true;
            break;
        }
        string item(name, n);
        if (item == "." || item == "..") continue;
        require(item.find('/') == string::npos && item.find('\0') == string::npos,
                "无效文件名称");
        bool folder = (attrs.flags & LIBSSH2_SFTP_ATTR_PERMISSIONS) &&
                      LIBSSH2_SFTP_S_ISDIR(attrs.permissions);
        if (count++) result += ',';
        result += "{\"name\":" + jsonQuoted(item) +
                  ",\"directory\":" + (folder ? "true" : "false") +
                  ",\"size\":" + to_string(attrs.filesize) +
                  ",\"mtime\":" + to_string(attrs.mtime) + "}";
    }
    return result + "],\"truncated\":" + (truncated ? "true}" : "false}");
}

void transfer(ra::Session& connection, const string& remotePath,
              const string& localPath, bool upload) {
    struct LocalFile {
        int fd;
        ~LocalFile() { if (fd >= 0) close(fd); }
    };
    int flags = (upload ? O_RDONLY : O_CREAT | O_EXCL | O_WRONLY) |
                O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK;
    LocalFile local{open(localPath.c_str(), flags, 0600)};
    require(local.fd >= 0, "本地文件无法打开或目标已存在");
    struct stat status{};
    require(fstat(local.fd, &status) == 0 && S_ISREG(status.st_mode), "请选择普通文件");
    try {
        connection.file({remotePath, to_string(local.fd)}, upload);
        if (!upload) require(fsync(local.fd) == 0, "本地写入失败");
    } catch (...) {
        // Only remove this call's own incomplete local download.
        struct stat current{};
        if (!upload && lstat(localPath.c_str(), &current) == 0 &&
            current.st_dev == status.st_dev && current.st_ino == status.st_ino) {
            unlink(localPath.c_str());
        }
        throw;
    }
}

struct Client : ra::Session {
    atomic<bool> closed{false};
    string pending;

    // PTY packets can split a UTF-8 scalar. Carry at most three trailing
    // bytes into the next poll instead of emitting replacement characters.
    string readTerminal(const string& input) {
        string bytes = pending + terminal(input);
        pending.clear();
        if (!bytes.empty()) {
            size_t i = bytes.size() - 1;
            while (i > 0 && bytes.size() - i < 4 && (bytes[i] & 0xc0) == 0x80) --i;
            const unsigned char lead = bytes[i];
            size_t length = lead >= 0xf0 ? 4 : lead >= 0xe0 ? 3 : lead >= 0xc2 ? 2 : 1;
            if (lead <= 0xf4 && bytes.size() - i < length) {
                pending = bytes.substr(i);
                bytes.resize(i);
            }
        }
        return bytes;
    }
};
mutex registry;
unordered_map<string, shared_ptr<Client>> clients;

string dispatch(const string& op, const string& id, const ra::Args& a) {
    if (op == "fingerprint" || op == "connect") {
        require(a.size() == (op == "connect" ? 6 : 2), "连接参数缺失");
        port(a[1]);
        if (op == "fingerprint") return ra::Session().handshake(a);
        auto client = make_shared<Client>();
        client->authenticate(a);
        lock_guard<mutex> hold(registry);
        require(clients.emplace(id, client).second, "连接已存在");
        return {};
    }

    shared_ptr<Client> client;
    {
        lock_guard<mutex> hold(registry);
        auto it = clients.find(id);
        if (it == clients.end() && op == "disconnect") return {};
        require(it != clients.end(), "请先连接服务器");
        client = it->second;
        if (op == "disconnect") {
            client->closed = true;
            clients.erase(it);
        }
    }
    if (op == "disconnect") {
        // Interrupt a blocking read or a long SFTP transfer without racing a
        // libssh2 call. The final outstanding owner releases the transport.
        if (!client->lock.try_lock()) shutdown(client->fd, SHUT_RDWR);
        else client->lock.unlock();
        return {};
    }
    unique_lock<mutex> serial(client->lock);
    require(!client->closed, "SSH 已断开");
    if (op == "exec") return client->exec(a);
    if (op == "terminal") return client->readTerminal(a.at(0));
    if (op == "list") return listing(*client, a.at(0));
    if (op == "download" || op == "upload") {
        transfer(*client, a.at(0), a.at(1), op == "upload");
    } else if (op == "startBoard") {
        require(!client->board, "请先停止现有服务");
        auto board = make_unique<ra::Board>(client->ssh, client->lock);
        int local = a.size() > 2 ? port(a[2], true) : 0;
        bool controlled = a.size()>3 && a.at(3)=="v2";
        int bound = board->start(a.at(0), port(a.at(1), controlled), local, controlled);
        client->board = std::move(board);
        return to_string(bound);
    } else if (op == "stopBoard") {
        auto board = std::move(client->board);
        serial.unlock(); // Joining the worker requires the session lock to be free.
        if (board && !a.empty() && a.at(0)=="finish")
            require(board->finish(),"未能确认服务停止，请重新检测。");
        board.reset();
    } else if (op == "boardState") {
        return client->board ? client->board->status() : "no";
    } else if (op == "boardStatus") {
        return client->board && client->board->active() ? "yes" : "no";
    } else {
        throw runtime_error("未知操作");
    }
    return {};
}

char* response(char flag, const char* bytes, size_t length) {
    char* output = static_cast<char*>(malloc(length + 2));
    if (!output) return nullptr;
    output[0] = flag;
    for (size_t i = 0; i < length; ++i) output[i+1] = bytes[i] ? bytes[i] : ' ';
    output[length+1] = '\0';
    return output;
}
} // namespace

extern "C" char* ra_call(const char* operation, const char* const* args, int count) {
    try {
        require(operation && args && count >= 1 && count <= 7 && args[0] && *args[0],
                "参数无效");
        std::string op(operation);
        bool fingerprint = op == "fingerprint";
        Parameters parameters;
        parameters.values.reserve(count);
        for (int i = fingerprint ? 0 : 1; i < count; ++i) {
            require(args[i] != nullptr, "缺少参数");
            parameters.values.emplace_back(args[i]);
        }
        auto result = dispatch(op, fingerprint ? "" : args[0], parameters.values);
        return response('+', result.data(), result.size());
    } catch (const std::exception& error) {
        return response('-', error.what(), std::strlen(error.what()));
    } catch (...) {
        constexpr char message[] = "原生操作失败";
        return response('-', message, sizeof(message)-1);
    }
}

extern "C" void ra_free(char* value) { std::free(value); }
#endif // RA_METRICS_ONLY

extern "C" int ra_curve(const double* pairs, int count, int budget, double smoothing,
                        double* result) {
    if (!pairs || !result || count <= 0 || count % 2 || count > 320000 ||
        budget < 4 || budget > 8192) return 0;
    try {
        const auto line = remote::curve(remote::Data(pairs, pairs + count), budget, smoothing);
        std::copy(line.begin(), line.end(), result);
        return static_cast<int>(line.size());
    } catch (...) {
        return 0;
    }
}

extern "C" void ra_rates(const double* previous, const double* next, double* result) {
    if (!result) return;
    if (previous && next) {
        try {
            auto values = remote::rates(remote::Data(previous, previous + 5),
                                        remote::Data(next, next + 5));
            std::copy(values.begin(), values.end(), result);
            return;
        } catch (...) {}
    }
    std::fill_n(result, 3, -1.0);
}

extern "C" int ra_idle(double load, double used, double limit, double limitMB) {
    return remote::idle(load, used, limit, limitMB);
}
