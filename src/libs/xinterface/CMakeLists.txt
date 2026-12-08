STORM_SETUP(
    TARGET_NAME xinterface
    TYPE storm_module
    DEPENDENCIES animation core geometry model renderer util
    TEST_DEPENDENCIES catch2
)
if (WIN32)
    # Retain the static AVI interface GUIDs, not the DirectDraw import library.
    # Legacy video playback still explicitly refuses the DirectDraw backend.
    target_link_libraries(xinterface PRIVATE amstrmid)
endif()
