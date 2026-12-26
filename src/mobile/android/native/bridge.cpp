#include <jni.h>
#include "metrics.hpp"

static remote::Data readValues(JNIEnv* env, jdoubleArray a) {
    jsize size=env->GetArrayLength(a);
    remote::Data result(size);
    if (size) env->GetDoubleArrayRegion(a,0,size,result.data());
    return result;
}
static jdoubleArray sendValues(JNIEnv* env, const remote::Data& a) {
    auto out=env->NewDoubleArray(a.size());
    if (out && !a.empty()) env->SetDoubleArrayRegion(out,0,a.size(),a.data());
    return out;
}

extern "C" JNIEXPORT jdoubleArray JNICALL
Java_io_remoteanything_mobile_Core_curve(JNIEnv* env,jobject,jdoubleArray a,jint n,jdouble s) {
    return sendValues(env,remote::curve(readValues(env,a),n,s));
}
extern "C" JNIEXPORT jdoubleArray JNICALL
Java_io_remoteanything_mobile_Core_rates(JNIEnv* env,jobject,jdoubleArray prev,jdoubleArray next) {
    return sendValues(env,remote::rates(readValues(env,prev),readValues(env,next)));
}
extern "C" JNIEXPORT jboolean JNICALL
Java_io_remoteanything_mobile_Core_idle(JNIEnv*,jobject,jdouble load,jdouble used,jdouble max,jdouble mib) {
    return remote::idle(load,used,max,mib);
}
