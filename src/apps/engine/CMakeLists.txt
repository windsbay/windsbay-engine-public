# this is something I really don't like but it seems there's not better way to ensure mimalloc is linked before c-runtime
#include(${CMAKE_BINARY_DIR}/conanbuildinfo_multi.cmake)
#if (WIN32)
#  set(MIMALLOC_DEP "$<IF:$<CONFIG:Release>,${CONAN_LIB_DIRS_MIMALLOC_RELEASE}/mimalloc.lib,${CONAN_LIB_DIRS_MIMALLOC_DEBUG}/mimalloc-debug.lib>")
#else()
#  set(MIMALLOC_DEP "$<IF:$<CONFIG:Release>,${CONAN_LIB_DIRS_MIMALLOC_RELEASE}/libmimalloc.so,${CONAN_LIB_DIRS_MIMALLOC_DEBUG}/libmimalloc-debug.so>")
#endif()

if (WIN32)
set(SYSTEM_DEPS
    "comctl32"
    "dbghelp"
    "winhttp"
)
else()
set(SYSTEM_DEPS "ffi")
endif()

STORM_SETUP(
    TARGET_NAME engine
    TYPE executable
    DEPENDENCIES

    ${MIMALLOC_DEP}

    # internal
    core
    diagnostics
    util
    window

    # external
    mimalloc
    sentry-native
    ${SDL2_LIBRARIES}
    zlib

    # system
    ${SYSTEM_DEPS}
)

if (WIN32)
    # The public source snapshot intentionally excludes historical artwork.
    # StormSetup's resource glob already regenerates this configuration when
    # files are added or removed; preserve every supported file that is present.
    set(wb_rc "${CMAKE_CURRENT_SOURCE_DIR}/rsrc/resource.rc")
    set_property(SOURCE "${wb_rc}" APPEND PROPERTY COMPILE_DEFINITIONS WINDSBAY_CMAKE_RESOURCE_PROBE)
    function(windsbay_optional_windows_asset file define)
        set(path "${CMAKE_CURRENT_SOURCE_DIR}/rsrc/${file}")
        if (EXISTS "${path}" AND NOT IS_DIRECTORY "${path}")
            set_property(SOURCE "${wb_rc}" APPEND PROPERTY COMPILE_DEFINITIONS "${define}")
            set_property(SOURCE "${wb_rc}" APPEND PROPERTY OBJECT_DEPENDS "${path}")
        else()
            message(STATUS "WindsBay: optional Windows resource not present: ${path}")
        endif()
    endfunction()
    windsbay_optional_windows_asset("storm.bmp" WINDSBAY_HAS_STORM_BITMAP)
    windsbay_optional_windows_asset("cursor1.cur" WINDSBAY_HAS_NULL_CURSOR)
    windsbay_optional_windows_asset("arrow.cur" WINDSBAY_HAS_DRAG_CURSOR)
    windsbay_optional_windows_asset("dragpoin.cur" WINDSBAY_HAS_NODROP_CURSOR)
    windsbay_optional_windows_asset("icon1.ico" WINDSBAY_HAS_APP_ICON)
endif()

# Windows runtime must have neither normal nor delay imports from legacy graphics DLLs.
