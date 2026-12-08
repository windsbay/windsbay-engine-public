STORM_SETUP(
    TARGET_NAME location
    TYPE storm_module
    DEPENDENCIES animation collide core geometry model renderer sea sound_service util
)

if (WIN32)
    # Private grass.h is the only D3DX consumer in this target.
    set_property(SOURCE src/grass.cpp src/location.cpp src/vm_interface.cpp
        APPEND PROPERTY INCLUDE_DIRECTORIES
        "$<TARGET_PROPERTY:directx,INTERFACE_INCLUDE_DIRECTORIES>")
endif()
