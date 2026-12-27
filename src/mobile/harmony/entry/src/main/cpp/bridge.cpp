#include "metrics.hpp"
#include "session.hpp"
#ifdef LOCAL_NODE_TEST
#include <node_api.h>
#else
#include <napi/native_api.h>
#endif

namespace {
using namespace std;
using Values=remote::Data;
string text(napi_env env,napi_value item) {
    size_t size=0;
    napi_get_value_string_utf8(env,item,nullptr,0,&size);
    string result(size,'\0');
    napi_get_value_string_utf8(env,item,result.data(),size+1,&size);
    return result;
}
napi_value stringValue(napi_env env,const string& str) {
    napi_value result;
    napi_create_string_utf8(env,str.data(),str.size(),&result);
    return result;
}
double number(napi_env env,napi_value value) {
    double v=0;
    napi_get_value_double(env,value,&v);
    return v;
}
Values readNumbers(napi_env env,napi_value array) {
    uint32_t n=0;
    napi_get_array_length(env,array,&n);
    Values result;
    for(uint32_t i=0;i<n;++i) {
        napi_value v;
        napi_get_element(env,array,i,&v);
        result.push_back(number(env,v));
    }
    return result;
}
napi_value arrayValue(napi_env env,const Values& a) {
    napi_value result;
    napi_create_array_with_length(env,a.size(),&result);
    for(size_t i=0;i<a.size();++i) {
        napi_value value;
        napi_create_double(env,a[i],&value);
        napi_set_element(env,result,i,value);
    }
    return result;
}
napi_value curve(napi_env env,napi_callback_info info) {
    size_t n=3;
    napi_value a[3]{};
    napi_get_cb_info(env,info,&n,a,nullptr,nullptr);
    double budget=number(env,a[1]);
    if(!(budget>=4 && budget<=8192)) return arrayValue(env,{});
    return arrayValue(env,remote::curve(readNumbers(env,a[0]),budget,number(env,a[2])));
}
napi_value rates(napi_env env,napi_callback_info info) {
    size_t n=2;
    napi_value a[2]{};
    napi_get_cb_info(env,info,&n,a,nullptr,nullptr);
    return arrayValue(env,remote::rates(readNumbers(env,a[0]),readNumbers(env,a[1])));
}
napi_value idle(napi_env env,napi_callback_info info) {
    size_t n=4;
    napi_value a[4]{},result;
    napi_get_cb_info(env,info,&n,a,nullptr,nullptr);
    napi_get_boolean(env,remote::idle(number(env,a[0]),number(env,a[1]),number(env,a[2]),number(env,a[3])),&result);
    return result;
}

struct Work {
    shared_ptr<ra::Sessions> sessions;
    string id,op,result,error;
    ra::Args args;
    napi_deferred promise = nullptr;
    napi_async_work item = nullptr;

    void wipeArgs() noexcept {
        for(auto& s:args) {
            volatile char* p=s.data();
            for(size_t i=0;i<s.size();i++) p[i]=0;
        }
        args.clear();
    }
    // Also cover setup failures and cancellation before the worker runs.
    ~Work() { wipeArgs(); }
    static void worker(napi_env,void* ptr) {
        auto& self=*static_cast<Work*>(ptr);
        try {
            for(auto& arg:self.args) ra::require(arg.find('\0')==string::npos,"参数无效");
            self.result=ra::execute(*self.sessions,self.id,self.op,self.args);
        } catch(const exception& ex) {
            self.error=ex.what();
        }
        self.wipeArgs();
    }
    static void done(napi_env env,napi_status status,void* ptr) {
        unique_ptr<Work> data(static_cast<Work*>(ptr));
        if(status!=napi_ok) data->error="操作已中断";
        if(data->error.empty()) napi_resolve_deferred(env,data->promise,stringValue(env,data->result));
        else {
            napi_value error;
            napi_create_error(env,nullptr,stringValue(env,data->error),&error);
            napi_reject_deferred(env,data->promise,error);
        }
        if(data->item) napi_delete_async_work(env,data->item);
    }
};
napi_value call(napi_env env,napi_callback_info info) {
    size_t n=3;
    napi_value a[3]{},promise;
    void* registry=nullptr;
    napi_get_cb_info(env,info,&n,a,nullptr,&registry);
    auto data=make_unique<Work>();
    data->sessions=*static_cast<shared_ptr<ra::Sessions>*>(registry);
    data->id=text(env,a[0]);
    data->op=text(env,a[1]);
    uint32_t len=0;
    napi_get_array_length(env,a[2],&len);
    for(uint32_t i=0;i<len;i++) {
        napi_value v;
        napi_get_element(env,a[2],i,&v);
        data->args.push_back(text(env,v));
    }
    if(napi_create_promise(env,&data->promise,&promise)!=napi_ok) {
        napi_throw_error(env,nullptr,"无法创建 SSH 异步操作");
        return nullptr;
    }
    auto status=napi_create_async_work(env,nullptr,stringValue(env,"RA SSH"),
                                       Work::worker,Work::done,data.get(),&data->item);
    if(status==napi_ok && data->item && napi_queue_async_work(env,data->item)==napi_ok) data.release();
    else Work::done(env,napi_cancelled,data.release());
    return promise;
}

napi_value init(napi_env env,napi_value exports) {
    auto registry=make_unique<shared_ptr<ra::Sessions>>(make_shared<ra::Sessions>());
    auto cleanup=[](void* data){ delete static_cast<shared_ptr<ra::Sessions>*>(data); };
    if(napi_add_env_cleanup_hook(env,cleanup,registry.get())!=napi_ok) {
        napi_throw_error(env,nullptr,"无法初始化 SSH 会话");
        return nullptr;
    }
    napi_property_descriptor methods[]={
        {"call",nullptr,call,nullptr,nullptr,nullptr,napi_default,registry.release()},
        {"curve",nullptr,curve,nullptr,nullptr,nullptr,napi_default,nullptr},
        {"idle",nullptr,idle,nullptr,nullptr,nullptr,napi_default,nullptr},
        {"rates",nullptr,rates,nullptr,nullptr,nullptr,napi_default,nullptr}
    };
    napi_define_properties(env,exports,4,methods);
    return exports;
}
}
#ifdef LOCAL_NODE_TEST
NAPI_MODULE(metrics,init)
#else
static napi_module module={1,0,nullptr,init,"metrics",nullptr,{nullptr}};
extern "C" __attribute__((constructor)) void RegisterMetrics() { napi_module_register(&module); }
#endif
