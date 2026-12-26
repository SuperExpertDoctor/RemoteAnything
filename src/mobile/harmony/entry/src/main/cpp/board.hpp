#pragma once
#include <arpa/inet.h>
#include <atomic>
#include <thread>

namespace ra {
// Each active browser socket owns one direct-tcpip channel. The SSH session
// lock is released between polls, so command, SFTP and metrics channels use
// the same authenticated transport without another copy of the credentials.
class Board {
    struct Client {
        int fd;
        LIBSSH2_CHANNEL* channel;
        string buffer;
    };
    LIBSSH2_SESSION* ssh;
    mutex& gate;
    int listener=-1;
    LIBSSH2_CHANNEL* service=nullptr;
    vector<Client> clients;
    atomic<bool> quit{false};
    thread worker;

    bool relay(Client& c) {
        char data[16384];
        auto n=recv(c.fd,data,sizeof(data),MSG_DONTWAIT);
        if(n==0 || (n<0 && errno!=EAGAIN && errno!=EWOULDBLOCK)) return false;
        for(ssize_t i=0;i<n;) {
            auto sent=libssh2_channel_write(c.channel,data+i,n-i);
            if(sent<=0) return false;
            i+=sent;
        }
        if(c.buffer.empty()) {
            libssh2_session_set_blocking(ssh,0);
            auto read=libssh2_channel_read(c.channel,data,sizeof(data));
            libssh2_session_set_blocking(ssh,1);
            if(read>0) c.buffer.assign(data,read);
            else if(read!=LIBSSH2_ERROR_EAGAIN) return false;
        }
        if(!c.buffer.empty()) {
            int flags=MSG_DONTWAIT;
#if defined(MSG_NOSIGNAL)
            flags|=MSG_NOSIGNAL;
#endif
            auto sent=send(c.fd,c.buffer.data(),c.buffer.size(),flags);
            if(sent>0) c.buffer.erase(0,sent);
            else if(errno!=EAGAIN && errno!=EWOULDBLOCK) return false;
        }
        return true;
    }
    void loop(int remote) {
        while(!quit) {
            this_thread::sleep_for(chrono::milliseconds(clients.empty()?50:6));
            lock_guard<mutex> lk(gate);
            char diagnostic[4096];
            libssh2_session_set_blocking(ssh,0);
            auto n=libssh2_channel_read(service,diagnostic,sizeof(diagnostic));
            libssh2_session_set_blocking(ssh,1);
            if(libssh2_channel_eof(service) || (n<0 && n!=LIBSSH2_ERROR_EAGAIN)) {
                quit=true;
                break;
            }
            int client=accept(listener,nullptr,nullptr);
#if defined(SO_NOSIGPIPE)
            if(client>=0) {
                int on=1;
                if(setsockopt(client,SOL_SOCKET,SO_NOSIGPIPE,&on,sizeof(on))) {
                    close(client);
                    client=-1;
                }
            }
#endif
            if(client>=0) {
                auto ch=clients.size()<12 ?
                    libssh2_channel_direct_tcpip(ssh,"127.0.0.1",remote):nullptr;
                if(ch) clients.push_back({client,ch,{}});
                else close(client);
            }
            for(auto it=clients.begin();it!=clients.end();) {
                if(relay(*it)) ++it;
                else {
                    close(it->fd);
                    libssh2_channel_free(it->channel);
                    it=clients.erase(it);
                }
            }
        }
    }
public:
    Board(LIBSSH2_SESSION* conn,mutex& lock):ssh(conn),gate(lock){}
    int start(const string& command,int remote,int local=0) {
        listener=socket(AF_INET,SOCK_STREAM,0);
        sockaddr_in address{};
        address.sin_family=AF_INET;
        address.sin_port=htons(local);
        address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
        socklen_t size=sizeof(address);
        auto ptr=reinterpret_cast<sockaddr*>(&address);
        require(listener>=0 && !fcntl(listener,F_SETFL,O_NONBLOCK) && !::bind(listener,ptr,size)
            && !listen(listener,8) && !getsockname(listener,ptr,&size),"本地端口分配失败");
        service=libssh2_channel_open_session(ssh);
        require(service && !libssh2_channel_request_pty(service,"dumb")
            && !libssh2_channel_exec(service,command.c_str()),"TensorBoard 启动失败");
        worker=thread([this,remote] { loop(remote); });
        return ntohs(address.sin_port);
    }
    bool active() const { return !quit; }
    ~Board() {
        quit=true;
        unique_lock<mutex> lk(gate,defer_lock);
        if(worker.joinable()) {
            worker.join();
            lk.lock();
        }
        if(listener>=0) close(listener);
        for(auto& client:clients) {
            close(client.fd);
            libssh2_channel_free(client.channel);
        }
        if(service) {
            libssh2_channel_write(service,"\3",1);
            libssh2_channel_free(service);
        }
    }
};
}
