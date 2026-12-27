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
    // All fields below are accessed under the session gate.
    bool controlled=false;
    string reply,phase;
    bool command(const char* text, size_t size) {
        return libssh2_channel_write(service,text,size)==static_cast<ssize_t>(size);
    }
    void consume(const char* data,size_t size,int& port) {
        reply.append(data,size);
        auto next=reply.find('\n');
        while(next!=string::npos) {
            auto line=reply.substr(0,next);
            reply.erase(0,next+1);
            if(!line.empty() && line.back()=='\r') line.pop_back();
            if(line.rfind("RA_TB READY ",0)==0 && phase=="starting") {
                int parsed=0;
                auto digits=line.substr(12);
                if(!digits.empty() && digits.size()<=5 && digits.find_first_not_of("0123456789")==string::npos)
                    parsed=stoi(digits);
                if(parsed>0 && parsed<=65535 && (!port || parsed==port)) {
                    port=parsed;
                    phase="ready "+to_string(port);
                } else { phase="error 端口校验失败"; quit=true; }
            } else if(line=="RA_TB STOPPED") {
                phase="stopped";
                quit=true;
            } else if(line.rfind("RA_TB ERROR ",0)==0) {
                phase="error "+line.substr(12,768);
                quit=true;
            }
            next=reply.find('\n');
        }
        if(reply.size()>8192) { phase="error 服务返回内容过长"; quit=true; }
    }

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
        auto heartbeat=chrono::steady_clock::now()+chrono::seconds(10);
        while(!quit) {
            this_thread::sleep_for(chrono::milliseconds(clients.empty()?50:6));
            lock_guard<mutex> lk(gate);
            char diagnostic[4096];
            libssh2_session_set_blocking(ssh,0);
            auto n=libssh2_channel_read(service,diagnostic,sizeof(diagnostic));
            libssh2_session_set_blocking(ssh,1);
            if(controlled && n>0) consume(diagnostic,static_cast<size_t>(n),remote);
            if(quit || (n<=0 && libssh2_channel_eof(service)) || (n<0 && n!=LIBSSH2_ERROR_EAGAIN)) {
                quit=true;
                break;
            }
            if(controlled) {
                if(chrono::steady_clock::now()>=heartbeat) {
                    if(!command("PING\n",5)) { quit=true; break; }
                    heartbeat=chrono::steady_clock::now()+chrono::seconds(10);
                }
                if(phase.rfind("ready ",0)!=0) continue;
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
    int start(const string& command,int remote,int local=0,bool useController=false) {
        controlled=useController;
        phase=controlled?"starting":"yes";
        require(remote>=(controlled?0:1) && remote<=65535 && local>=0 && local<=65535,"端口无效");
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
        require(service && (controlled || !libssh2_channel_request_pty(service,"dumb"))
            && !libssh2_channel_exec(service,command.c_str()),"TensorBoard 启动失败");
        worker=thread([this,remote] { loop(remote); });
        return ntohs(address.sin_port);
    }
    bool active() const { return !quit; }
    string status() const {
        if(phase.rfind("error ",0)==0 || phase=="stopped") return phase;
        return quit?"no":phase;
    }
    // Called with NO session lock. A closed link never implies permission to
    // tear down tmux; only an explicit stop waits for a verified acknowledgement.
    bool finish() {
        if(!controlled) return true;
        {
            lock_guard<mutex> lk(gate);
            if(quit || !command("STOP\n",5)) return false;
        }
        for(int i=0;i<180 && !quit;++i)
            this_thread::sleep_for(chrono::milliseconds(50));
        lock_guard<mutex> lk(gate);
        return phase=="stopped";
    }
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
            if(controlled) libssh2_channel_send_eof(service);
            else libssh2_channel_write(service,"\3",1);
            libssh2_channel_free(service);
        }
    }
};
}
