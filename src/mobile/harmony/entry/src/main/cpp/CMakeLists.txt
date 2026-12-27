cmake_minimum_required(VERSION 3.16)
project(metrics LANGUAGES CXX)
set(SSH_LIBS "${CMAKE_CURRENT_SOURCE_DIR}/vendor/libs/${OHOS_ARCH}")
if(EXISTS "${SSH_LIBS}/libcrypto.a")
    # build-ssh.sh builds both static libraries with the same OHOS sysroot.
    add_library(libssh2-oh::ssh2 STATIC IMPORTED)
    set_target_properties(libssh2-oh::ssh2 PROPERTIES
        IMPORTED_LOCATION "${SSH_LIBS}/libssh2.a"
        INTERFACE_INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/vendor/include"
        INTERFACE_LINK_LIBRARIES "${SSH_LIBS}/libcrypto.a")
else()
    include(vendor/include/libssh2-oh.cmake)
endif()
add_library(metrics SHARED bridge.cpp)
target_compile_features(metrics PRIVATE cxx_std_17)
target_include_directories(metrics PRIVATE ../../../../../shared)
target_link_libraries(metrics PRIVATE libace_napi.z.so libssh2-oh::ssh2)
