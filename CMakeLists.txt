cmake_minimum_required(VERSION 3.18)
project(storm-engine)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
include(conan)
include(StormSetup)

option(STORM_ENABLE_CRASH_REPORTS "Enable automatic crash reports" OFF)
option(STORM_ENABLE_STEAM "Enable Steam integration" OFF)
option(STORM_ENABLE_SAFE_MODE "Enable additional runtime checks" OFF)
option(WINDSBAY_RUNTIME_IDENTITY "Use WindsBay window title and user data directory" OFF)
option(STORM_USE_CONAN_SDL "Use sdl from conan" ON)
option(WINDSBAY_WINDOWS_PCM_AUDIO "Use the limited Windows SDL2 PCM scene-cue backend instead of FMOD" OFF)
if (WINDSBAY_WINDOWS_PCM_AUDIO AND (NOT WIN32 OR NOT STORM_USE_CONAN_SDL))
    message(FATAL_ERROR "WINDSBAY_WINDOWS_PCM_AUDIO needs Windows and the existing Conan SDL2 backend.")
endif()
if (NOT WIN32)
    option(STORM_MESA_NINE "Use Gallium Nine from Mesa for native D3D9 API" OFF)
endif()

option(WINDSBAY_MSVC_RELEASE_REPRO "Enable the tested deterministic MSVC x64 PCM Release profile" OFF)
if (WINDSBAY_MSVC_RELEASE_REPRO)
    if (NOT WIN32 OR NOT CMAKE_C_COMPILER_ID STREQUAL "MSVC" OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "MSVC"
        OR NOT CMAKE_C_COMPILER_VERSION VERSION_EQUAL "19.44.35228"
        OR NOT CMAKE_CXX_COMPILER_VERSION VERSION_EQUAL "19.44.35228"
        OR NOT CMAKE_C_COMPILER_ARCHITECTURE_ID STREQUAL "x64"
        OR NOT CMAKE_CXX_COMPILER_ARCHITECTURE_ID STREQUAL "x64"
        OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8 OR NOT WINDSBAY_WINDOWS_PCM_AUDIO)
        message(FATAL_ERROR "The reproducibility profile requires the measured MSVC 19.44.35228 Windows x64 PCM toolchain.")
    endif()
    # Scope the known experimental /d1trimfile to the tested compiler. Keep
    # source-relative diagnostic filenames, not checkout-dependent absolute paths.
    string(REPLACE "/" "\\" _wb_native_root "${CMAKE_CURRENT_SOURCE_DIR}")
    add_compile_options(
        "$<$<AND:$<CONFIG:Release>,$<COMPILE_LANGUAGE:C,CXX>>:/Brepro>"
        "$<$<AND:$<CONFIG:Release>,$<COMPILE_LANGUAGE:C,CXX>>:/d1trimfile:${_wb_native_root}\\>")
endif()

### Set up output paths
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR})
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE ${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/Release)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_DEBUG ${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/Debug)

set(STORM_WATERMARK_FILE ${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/watermark.hpp CACHE FILEPATH "Include file containing build revision, etc." FORCE)

if (WIN32)
    set(SDL2_LIBRARIES "sdl")
else()
    include(linux)
endif()

### Set up third-party dependencies
set(ENV{CONAN_REVISIONS_ENABLED} 1)
conan_add_remote(NAME storm
    URL https://storm.jfrog.io/artifactory/api/conan/conan-remote
    VERIFY_SSL True
)
normalize_booleans(STORM_ENABLE_CRASH_REPORTS STORM_ENABLE_STEAM STORM_USE_CONAN_SDL WINDSBAY_WINDOWS_PCM_AUDIO)
conan_cmake_run(CONANFILE conanfile.py
    BASIC_SETUP CMAKE_TARGETS
    BUILD missing
    OPTIONS
        output_directory=${CMAKE_RUNTIME_OUTPUT_DIRECTORY}
        watermark_file=${STORM_WATERMARK_FILE}
        crash_reports=${STORM_ENABLE_CRASH_REPORTS}
        steam=${STORM_ENABLE_STEAM}
        conan_sdl=${STORM_USE_CONAN_SDL}
        windows_pcm_audio=${WINDSBAY_WINDOWS_PCM_AUDIO}
)

### Define library ALIASes for use without CONAN_PKG:: prefix
foreach (conan_target ${CONAN_TARGETS})
    string(REPLACE "CONAN_PKG::" "" unprefixed_target ${conan_target})
	add_library(${unprefixed_target} ALIAS ${conan_target})
endforeach()
###

# Do not allow the opt-in build to reuse an old FMOD dependency cache/descriptor.
if (WINDSBAY_WINDOWS_PCM_AUDIO AND (TARGET fmod OR NOT TARGET sdl))
    message(FATAL_ERROR "Use a fresh Conan graph resolved with windows_pcm_audio=True and conan_sdl=True.")
endif()

### Set up build scripts
set(SRC_DIRS "src" CACHE STRING "File locations for public header files" FORCE)
set(PUBLIC_INCLUDE_DIRS "include" CACHE STRING "File locations for source files" FORCE)
set(TESTSUITE_DIRS "testsuite" CACHE STRING "File locations for tests" FORCE)
set(RESOURCE_DIRS "rsrc" CACHE STRING "File locations for tests" FORCE)

set(SOURCE_FILE_EXTENSIONS "*.cpp" CACHE STRING "File extensions for source files" FORCE)
set(HEADER_FILE_EXTENSIONS "*.h" "*.hpp" CACHE STRING "File extensions for header files" FORCE)
###

add_subdirectory(src)
if (WINDSBAY_MSVC_RELEASE_REPRO)
    foreach (_wb_target IN ITEMS engine windsbay-d3d11-viewer util-test xinterface-test)
        if (TARGET ${_wb_target})
            # Keep full debug output, but embed its stable basename in the PE.
            target_link_options(${_wb_target} PRIVATE
                "$<$<CONFIG:Release>:/Brepro>"
                "$<$<CONFIG:Release>:/PDBALTPATH:$<TARGET_PDB_FILE_NAME:${_wb_target}>>")
        endif()
    endforeach()
endif()

set_property(DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} PROPERTY VS_STARTUP_PROJECT engine)
