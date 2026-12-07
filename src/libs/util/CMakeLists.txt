if(WINDSBAY_RUNTIME_IDENTITY)
    set_source_files_properties(src/runtime_identity.cpp PROPERTIES COMPILE_DEFINITIONS WINDSBAY_RUNTIME_IDENTITY)
endif()

STORM_SETUP(
    TARGET_NAME util
    TYPE library
    TEST_DEPENDENCIES catch2
)
