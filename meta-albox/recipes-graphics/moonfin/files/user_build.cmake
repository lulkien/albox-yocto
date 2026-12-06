cmake_minimum_required(VERSION 3.10)

set(TARGET moonfin-runner)

set(USER_APP_SRCS
  ${USER_PROJECT_PATH}/flutter/generated_plugin_registrant.cc
  ${USER_PROJECT_PATH}/moonfin_video_plugin.cc
  ${USER_PROJECT_PATH}/flutter_window.cc
  ${USER_PROJECT_PATH}/main.cc
)

set(USER_APP_INCLUDE_DIRS
  src/client_wrapper/include
  src/flutter/shell/platform/common/client_wrapper
  src/flutter/shell/platform/common/client_wrapper/include
  src/flutter/shell/platform/common/client_wrapper/include/flutter
  src/flutter/shell/platform/common/public
  src/flutter/shell/platform/linux_embedded/public
  ${USER_PROJECT_PATH}
)

set(USER_APP_LIBRARIES mpv)
