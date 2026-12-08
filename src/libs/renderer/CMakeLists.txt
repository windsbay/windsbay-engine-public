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

    # Only the FX9 implementation needs the old D3DX SDK. Do not propagate
    # its include path through the native renderer's compatibility API.
    set_property(SOURCE src/effects.cpp APPEND PROPERTY INCLUDE_DIRECTORIES
        "$<TARGET_PROPERTY:directx,INTERFACE_INCLUDE_DIRECTORIES>")
endif()
