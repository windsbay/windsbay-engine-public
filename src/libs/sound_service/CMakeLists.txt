if (WINDSBAY_WINDOWS_PCM_AUDIO)
    set(WB_SOUND_BACKEND sdl)
else()
    set(WB_SOUND_BACKEND fmod)
endif()

STORM_SETUP(
    TARGET_NAME sound_service
    TYPE storm_module
    DEPENDENCIES core ${WB_SOUND_BACKEND} renderer
)
# StormSetup marks collected translation units compilable; select exactly one
# service factory after it runs. The production/default FMOD code is untouched.
if (WINDSBAY_WINDOWS_PCM_AUDIO)
    set_source_files_properties("${CMAKE_CURRENT_SOURCE_DIR}/src/sound_service.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/debug_entity.cpp"
        PROPERTIES HEADER_FILE_ONLY TRUE)
else()
    set_source_files_properties("${CMAKE_CURRENT_SOURCE_DIR}/src/pcm_sdl_sound_service.cpp"
        PROPERTIES HEADER_FILE_ONLY TRUE)
endif()
