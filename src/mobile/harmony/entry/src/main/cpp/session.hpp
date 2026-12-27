#pragma once
#include <libssh2.h>
#include <libssh2_sftp.h>
#include <fcntl.h>
#include <cerrno>
#include <netdb.h>
#include <poll.h>
#include <unistd.h>
#include <sys/socket.h>
#include <algorithm>
#include <chrono>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace ra {
using namespace std;
using Args = vector<string>;
inline void require(bool value,const char* message) {
    if (!value) throw runtime_error(message);
}

// OpenSSH formats host key digests as unpadded base64.
inline string fingerprint(const char* hash) {
    require(hash!=nullptr,"服务器未提供主机指纹");
    const string alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    string text="SHA256:";
    unsigned value=0, bits=0;
    for(int i=0;i<32;i++) {
        value=(value<<8) | static_cast<unsigned char>(hash[i]);
        bits+=8;
        while(bits>=6) { bits-=6; text+=alphabet[(value>>bits)&63]; }
    }
    if(bits) text+=alphabet[(value<<(6-bits))&63];
    return text;
}

inline int dial(const string& name,const string& port) {
    addrinfo hints{},*list=nullptr;
    hints.ai_socktype=SOCK_STREAM;
    hints.ai_flags=AI_NUMERICSERV;
    require(getaddrinfo(name.c_str(),port.c_str(),&hints,&list)==0,"地址解析失败");
    unique_ptr<addrinfo,decltype(&freeaddrinfo)> release(list,freeaddrinfo);
    for(auto p=list;p;p=p->ai_next) {
        int fd=socket(p->ai_family,p->ai_socktype,p->ai_protocol);
        if(fd<0) continue;
#if defined(SO_NOSIGPIPE)
        int on=1;
        if(setsockopt(fd,SOL_SOCKET,SO_NOSIGPIPE,&on,sizeof(on))) { close(fd); continue; }
#endif
        if(fcntl(fd,F_SETFL,O_NONBLOCK)==0) {
            int rc=connect(fd,p->ai_addr,p->ai_addrlen);
            if(rc!=0 && errno==EINPROGRESS) {
                pollfd pf{fd,POLLOUT,0};
                int status=0;
                socklen_t length=sizeof(status);
                if(poll(&pf,1,9000)>0 && !getsockopt(fd,SOL_SOCKET,SO_ERROR,&status,&length)) rc=status;
            }
            if(rc==0 && !fcntl(fd,F_SETFL,0)) return fd;
        }
        close(fd);
    }
    throw runtime_error("SSH 连接超时或端口不可用");
}

} // namespace ra
#include "board.hpp"

namespace ra {
struct Session {
    unique_ptr<Board> board;
    mutex lock;
    LIBSSH2_SESSION* ssh=nullptr;
    LIBSSH2_CHANNEL* shell=nullptr;
    int fd=-1;
    ~Session() {
        board.reset();
        if(shell) libssh2_channel_free(shell);
        if(ssh) {
            libssh2_session_disconnect(ssh,"Closed");
            libssh2_session_free(ssh);
        }
        if(fd>=0) close(fd);
    }
    string handshake(const Args& a) {
        static int init=libssh2_init(0);
        require(init==0,"SSH 初始化失败");
        fd=dial(a.at(0),a.at(1));
        ssh=libssh2_session_init();
        require(ssh!=nullptr,"SSH 会话初始化失败");
        libssh2_session_set_timeout(ssh,15000);
        libssh2_session_set_blocking(ssh,1);
        auto methods=[&](int group,const char* list) {
            require(libssh2_session_method_pref(ssh,group,list)==0,"SSH 算法不可用");
        };
        methods(LIBSSH2_METHOD_HOSTKEY,
            "ssh-ed25519,ecdsa-sha2-nistp256,ecdsa-sha2-nistp384,ecdsa-sha2-nistp521,rsa-sha2-512,rsa-sha2-256");
        methods(LIBSSH2_METHOD_KEX,
            "curve25519-sha256,curve25519-sha256@libssh.org,ecdh-sha2-nistp256,diffie-hellman-group14-sha256");
        for(int type:{LIBSSH2_METHOD_CRYPT_CS,LIBSSH2_METHOD_CRYPT_SC})
            methods(type,"aes256-gcm@openssh.com,aes128-gcm@openssh.com,aes256-ctr,aes128-ctr");
        for(int type:{LIBSSH2_METHOD_MAC_CS,LIBSSH2_METHOD_MAC_SC})
            methods(type,"hmac-sha2-256-etm@openssh.com,hmac-sha2-512-etm@openssh.com,hmac-sha2-256,hmac-sha2-512");
        require(libssh2_session_handshake(ssh,fd)==0,"SSH 握手失败");
        return fingerprint(libssh2_hostkey_hash(ssh,LIBSSH2_HOSTKEY_HASH_SHA256));
    }
    void authenticate(const Args& a) {
        require(handshake(a)==a.at(2),"主机密钥不一致，已拒绝连接");
        const auto &user=a.at(3), &password=a.at(4), &key=a.at(5);
        int rc=key.empty() ?
            libssh2_userauth_password_ex(ssh,user.data(),static_cast<unsigned int>(user.size()),
                                         password.data(),static_cast<unsigned int>(password.size()),nullptr) :
            libssh2_userauth_publickey_frommemory(ssh,user.data(),user.size(),nullptr,0,key.data(),key.size(),
                                                password.empty()?nullptr:password.c_str());
        require(rc==0,"认证失败，请核对用户名、密码或密钥格式");
    }
    void writeTo(LIBSSH2_CHANNEL* ch,const string& bytes) {
        size_t pos=0;
        while(pos<bytes.size()) {
            auto n=libssh2_channel_write(ch,bytes.data()+pos,bytes.size()-pos);
            require(n>0,"SSH 写入失败");
            pos+=n;
        }
    }
    string exec(const Args& a) {
        auto* ch=libssh2_channel_open_session(ssh);
        require(ch!=nullptr,"无法打开 SSH 通道");
        unique_ptr<LIBSSH2_CHANNEL,decltype(&libssh2_channel_free)> channel(ch,libssh2_channel_free);
        libssh2_channel_handle_extended_data2(ch,LIBSSH2_CHANNEL_EXTENDED_DATA_MERGE);
        require(libssh2_channel_exec(ch,a.at(0).c_str())==0,"命令启动失败");
        if(a.size()>1) writeTo(ch,a[1]);
        libssh2_channel_send_eof(ch);
        string result;
        char buf[16384];
        auto timeout=chrono::steady_clock::now()+chrono::seconds(45);
        for(;;) {
            auto n=libssh2_channel_read(ch,buf,sizeof(buf));
            require(n>=0 && chrono::steady_clock::now()<timeout,"读取超时");
            if(n==0) break;
            require(result.size()+n<16*1024*1024,"输出超过 16 MiB");
            result.append(buf,n);
        }
        return result;
    }
    string terminal(const string& input) {
        if(shell && libssh2_channel_eof(shell)) {
            libssh2_channel_free(shell);
            shell=nullptr;
        }
        if(!shell) {
            auto* ch=libssh2_channel_open_session(ssh);
            require(ch!=nullptr,"无法打开终端");
            unique_ptr<LIBSSH2_CHANNEL,decltype(&libssh2_channel_free)> tmp(ch,libssh2_channel_free);
            require(!libssh2_channel_request_pty(ch,"dumb") && !libssh2_channel_shell(ch),"无法打开 PTY");
            shell=tmp.release();
        }
        if(!input.empty()) writeTo(shell,input);
        string result;
        char data[8192];
        libssh2_session_set_blocking(ssh,0);
        while(result.size()<65536) {
            auto n=libssh2_channel_read(shell,data,sizeof(data));
            if(n<=0) break;
            result.append(data,n);
        }
        libssh2_session_set_blocking(ssh,1);
        return result;
    }
    void file(const Args& a,bool upload) {
        auto s=libssh2_sftp_init(ssh);
        require(s!=nullptr,"未开启 SFTP");
        unique_ptr<LIBSSH2_SFTP,decltype(&libssh2_sftp_shutdown)> release(s,libssh2_sftp_shutdown);
        const string& path=a.at(0);
        int local=stoi(a.at(1));
        auto mode=upload?LIBSSH2_FXF_WRITE|LIBSSH2_FXF_CREAT|LIBSSH2_FXF_EXCL:LIBSSH2_FXF_READ;
        auto handle=libssh2_sftp_open(s,path.c_str(),mode,0600);
        require(handle!=nullptr,"无法打开远程文件，上传不会覆盖已有文件");
        unique_ptr<LIBSSH2_SFTP_HANDLE,decltype(&libssh2_sftp_close_handle)> closeFile(handle,libssh2_sftp_close_handle);
        char data[32768];
        for(;;) {
            auto n=upload?read(local,data,sizeof(data)):libssh2_sftp_read(handle,data,sizeof(data));
            if(n==0) break;
            require(n>0,"读取文件失败");
            for(ssize_t pos=0;pos<n;) {
                auto sent=upload?libssh2_sftp_write(handle,data+pos,n-pos):write(local,data+pos,n-pos);
                require(sent>0,"写入文件失败");
                pos+=sent;
            }
        }
        require(libssh2_sftp_close_handle(closeFile.release())==0,"SFTP 写入未确认");
    }
};

// Owned by one JS environment. Pending work keeps it alive only while in use.
struct Sessions {
    mutex guard;
    unordered_map<string,shared_ptr<Session>> connections;
};

inline string execute(Sessions& owner,const string& id,const string& operation,const Args& args) {
    auto& guard=owner.guard;
    auto& sessions=owner.connections;
    if(operation=="fingerprint") return Session().handshake(args);
    if(operation=="login") {
        auto session=make_shared<Session>();
        session->authenticate(args);
        lock_guard<mutex> lk(guard);
        require(sessions.emplace(id,session).second,"连接已存在");
        return "";
    }
    shared_ptr<Session> session;
    {
        lock_guard<mutex> lk(guard);
        auto found=sessions.find(id);
        require(found!=sessions.end(),"请先连接服务器");
        session=found->second;
        if(operation=="close") { sessions.erase(found); return ""; }
    }
    unique_lock<mutex> lk(session->lock);
    if(operation=="stop") {
        auto old=std::move(session->board);
        lk.unlock();
        if(old && !args.empty() && args.at(0)=="finish")
            require(old->finish(),"未能确认服务停止，请重新检测。");
        old.reset();
        return "";
    }
    if(operation=="start") {
        require(!session->board,"请先停止现有服务");
        auto b=make_unique<Board>(session->ssh,session->lock);
        int port=b->start(args.at(0),stoi(args.at(1)),args.size()>2?stoi(args.at(2)):0,args.size()>3 && args.at(3)=="v2");
        session->board=std::move(b);
        return to_string(port);
    }
    if(operation=="boardState") return session->board?session->board->status():"no";
    if(operation=="serving") return session->board && session->board->active()?"yes":"no";
    if(operation=="exec") return session->exec(args);
    if(operation=="shell") return session->terminal(args.at(0));
    require(operation=="upload" || operation=="download","未知操作");
    session->file(args,operation=="upload");
    return "";
}
}
