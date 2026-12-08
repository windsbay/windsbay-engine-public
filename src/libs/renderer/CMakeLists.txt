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
    # Apply after STORM_SETUP, which marks all collected .cpp files compilable.
    # Keep the uninstantiated DX9 timer as reference source only; the
    # gpu_timing_* settings now use D3D11 FrameTiming.
    set_source_files_properties("${CMAKE_CURRENT_SOURCE_DIR}/src/gpu_frame_timer.cpp"
        PROPERTIES HEADER_FILE_ONLY TRUE)

    # Legacy renderer-facing structs/FVF and inline math still need the DirectX
    # headers, not the Conan package's D3DX9/DxErr/DXGUID link interface.
    target_include_directories(renderer SYSTEM PUBLIC
        "$<TARGET_PROPERTY:directx,INTERFACE_INCLUDE_DIRECTORIES>")
endif()
