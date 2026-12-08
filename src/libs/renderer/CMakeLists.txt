if (WIN32)
    set(SYSTEM_DEPS "legacy_stdio_definitions" "windsbay-d3d11")
else()
    set(LEGACY_DIRECTX_TARGET directx)
    set(SYSTEM_DEPS "${NATIVE_D3D9_LIBS}")
endif()

STORM_SETUP(
    TARGET_NAME renderer
    TYPE storm_module
    DEPENDENCIES core ${LEGACY_DIRECTX_TARGET} util ${SYSTEM_DEPS}
)

if (WIN32)
    # Legacy renderer-facing structs/FVF and inline math still need the DirectX
    # headers, not the Conan package's D3DX9/DxErr/DXGUID link interface.
    target_include_directories(renderer SYSTEM PUBLIC
        "$<TARGET_PROPERTY:directx,INTERFACE_INCLUDE_DIRECTORIES>")
    # Keep one actually used static diagnostics library. Link its file, not
    # the Conan target interface, which also reintroduces d3d9.
    if (TARGET CONAN_LIB::directx_DxErr)
        target_link_libraries(renderer PRIVATE "$<TARGET_FILE:CONAN_LIB::directx_DxErr>")
    else()
        foreach(config IN LISTS CMAKE_CONFIGURATION_TYPES)
            string(TOLOWER "${config}" config_lower)
            set(dxerr_target "CONAN_LIB::directx_DxErr${config_lower}")
            if (NOT TARGET "${dxerr_target}" AND NOT config_lower STREQUAL "debug")
                set(dxerr_target CONAN_LIB::directx_DxErrrelease)
            endif()
            if (NOT TARGET "${dxerr_target}")
                message(FATAL_ERROR "Missing Conan DxErr static library for ${config}")
            endif()
            target_link_libraries(renderer PRIVATE "$<$<CONFIG:${config}>:$<TARGET_FILE:${dxerr_target}>>")
        endforeach()
    endif()
endif()
