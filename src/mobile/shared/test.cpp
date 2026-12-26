#include "metrics.hpp"
#include <cassert>

int main() {
    using namespace remote;
    Data samples;
    for (int i=0; i<5000; ++i) {
        samples.insert(samples.end(), {double(i), i==251?200.:i==252?-30.:3.});
    }
    auto small=curve(samples,120,0);
    assert(small.size()<=240 && small[0]==0 && small[small.size()-2]==4999);
    assert(std::find(small.begin(),small.end(),-30.)!=small.end());
    assert(std::find(small.begin(),small.end(),200.)!=small.end());
    assert(curve({0,1,1,NAN,2,3},8,.5)==Data({0,1,2,2}));
    assert(rates({}, {})==Data(3,-1));
    assert(rates({1,200,50,100,100},{3,300,75,500,50})==Data({75,200,-1}));
    assert(idle(5,1024,5,1024) && !idle(-1,0,5,1024) && !idle(2,2048,5,1024));
}
