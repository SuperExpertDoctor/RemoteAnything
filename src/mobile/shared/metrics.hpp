#pragma once
#include <algorithm>
#include <cmath>
#include <vector>

namespace remote {
using Data = std::vector<double>;

// Input pairs (step, value), already ordered by step. Preserve the endpoints and
// each bucket's extrema so isolated spikes survive a phone-sized viewport.
inline Data curve(const Data& input, size_t budget, double smoothing) {
    Data clean;
    if (budget < 4 || budget > 8192 || !std::isfinite(smoothing)) return {};
    smoothing = std::clamp(smoothing, 0., .99);
    for (size_t i=1; i<input.size(); i+=2) {
        double x=input[i-1], y=input[i];
        if (!std::isfinite(x) || !std::isfinite(y)) continue;
        if (!clean.empty()) y = smoothing*clean.back() + (1.-smoothing)*y;
        clean.insert(clean.end(), {x,y});
    }
    size_t count=clean.size()/2;
    if (count<=budget) return clean;
    Data result{clean[0],clean[1]};
    size_t buckets=(budget-2)/2;
    for (size_t i=0; i<buckets; ++i) {
        size_t lo=1+(count-2)*i/buckets, hi=lo, end=1+(count-2)*(i+1)/buckets;
        for (size_t j=lo; j<end; ++j) {
            if (clean[2*j+1]<clean[2*lo+1]) lo=j;
            if (clean[2*j+1]>clean[2*hi+1]) hi=j;
        }
        if (lo>hi) std::swap(lo,hi);
        result.insert(result.end(), {clean[2*lo],clean[2*lo+1]});
        if (lo!=hi) result.insert(result.end(), {clean[2*hi],clean[2*hi+1]});
    }
    result.insert(result.end(),clean.end()-2,clean.end());
    return result;
}

// Sequential Linux counters: monotonic seconds, total/idle CPU ticks, RX/TX bytes.
// A first sample or reset is unavailable (-1), never presented as zero load.
inline Data rates(const Data& prev, const Data& next) {
    Data result(3,-1.);
    if (next.size()!=5 || prev.size()!=5 || next[0]<=prev[0]) return result;
    double total=next[1]-prev[1], idle=next[2]-prev[2];
    if (total>0 && idle>=0 && idle<=total) result[0]=100.*(1.-idle/total);
    for (size_t i=3; i<=4; ++i) {
        if (next[i]>=prev[i] && prev[i]>=0) result[i-2]=(next[i]-prev[i])/(next[0]-prev[0]);
    }
    return result;
}

inline bool idle(double load, double usedMiB, double limit, double limitMiB) {
    return load>=0 && load<=limit && usedMiB>=0 && usedMiB<=limitMiB;
}
}
