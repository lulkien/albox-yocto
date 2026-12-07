//
// Moonfin SGC runner plugin registrant.
//

#include "generated_plugin_registrant.h"

#include <flutter/basic_message_channel.h>
#include <flutter/binary_messenger.h>
#include <flutter/encodable_value.h>
#include <flutter/event_channel.h>
#include <flutter/event_stream_handler.h>
#include <flutter/method_channel.h>
#include <flutter/plugin_registrar.h>
#include <flutter/standard_message_codec.h>
#include <flutter/standard_method_codec.h>

#include <cstdlib>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <sys/stat.h>
#include <utility>
#include <vector>

#include "moonfin_video_plugin.h"

namespace {

using flutter::EncodableList;
using flutter::EncodableMap;
using flutter::EncodableValue;
using flutter::MethodCall;
using flutter::MethodResult;

struct MethodReply {
  std::string name;
  EncodableValue value;
};

struct MethodStub {
  const char* name;
  std::vector<MethodReply> replies;
  EncodableValue fallback;
};

EncodableValue Map(std::initializer_list<std::pair<const char*, EncodableValue>> entries) {
  EncodableMap map;
  for (const auto& entry : entries) {
    map[EncodableValue(entry.first)] = entry.second;
  }
  return EncodableValue(std::move(map));
}

EncodableValue Position(double x, double y) {
  return Map({{"x", EncodableValue(x)}, {"y", EncodableValue(y)}});
}

EncodableValue Offset(double dx, double dy) {
  return Map({{"dx", EncodableValue(dx)}, {"dy", EncodableValue(dy)}});
}

EncodableValue Size(double width, double height) {
  return Map({{"width", EncodableValue(width)}, {"height", EncodableValue(height)}});
}

EncodableValue Rect(double x, double y, double width, double height) {
  return Map({{"x", EncodableValue(x)},
              {"y", EncodableValue(y)},
              {"width", EncodableValue(width)},
              {"height", EncodableValue(height)}});
}

const std::vector<MethodStub>& WindowManagerStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getId", {}, EncodableValue(0)},
      {"getTitleBarHeight", {}, EncodableValue(0)},
      {"getTitle", {}, EncodableValue("Moonfin")},
      {"getOpacity", {}, EncodableValue(1.0)},
      {"getPosition", {}, Position(0.0, 0.0)},
      {"getSize", {}, Size(1280.0, 720.0)},
      {"getBounds", {}, Rect(0.0, 0.0, 1280.0, 720.0)},
      {"getIsMaximized", {}, EncodableValue(false)},
      {"getIsMinimized", {}, EncodableValue(false)},
      {"getIsFullScreen", {}, EncodableValue(false)},
      {"getIsVisible", {}, EncodableValue(false)},
      {"getIsFocused", {}, EncodableValue(false)},
      {"hasShadow", {}, EncodableValue(false)},
      {"isMaximized", {}, EncodableValue(false)},
      {"isMinimized", {}, EncodableValue(false)},
      {"isFullScreen", {}, EncodableValue(false)},
      {"isVisible", {}, EncodableValue(false)},
      {"isFocused", {}, EncodableValue(false)},
      {"", {}, EncodableValue(true)},
  };
  return stubs;
}

const std::vector<MethodStub>& ScreenRetrieverStubs() {
  static const EncodableValue display = Map({
      {"id", EncodableValue("0")},
      {"name", EncodableValue("default")},
      {"size", Size(1920.0, 1080.0)},
      {"visiblePosition", Offset(0.0, 0.0)},
      {"visibleSize", Size(1920.0, 1080.0)},
      {"scaleFactor", EncodableValue(1.0)},
  });
  static const std::vector<MethodStub> stubs = {
      {"getPrimaryDisplay", {{"", display}}, EncodableValue()},
      {"getAllDisplays",
       {{"", Map({{"displays", EncodableValue(EncodableList{display})}})}},
       EncodableValue()},
      {"getCursorScreenPoint", {{"", Offset(0.0, 0.0)}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& GenericStubs() {
  static const std::vector<MethodStub> stubs = {
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& VolumeControllerStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getVolume", {}, EncodableValue(1.0)},
      {"isMuted", {}, EncodableValue(false)},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& SecureStorageStubs() {
  static const std::vector<MethodStub> stubs = {
      {"containsKey", {}, EncodableValue(false)},
      {"readAll", {{"", EncodableValue(EncodableMap())}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& UrlLauncherStubs() {
  static const std::vector<MethodStub> stubs = {
      {"canLaunch", {}, EncodableValue(false)},
      {"launch", {}, EncodableValue(false)},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& LocalNotificationsStubs() {
  static const std::vector<MethodStub> stubs = {
      {"initialize", {}, EncodableValue(true)},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& AudioSessionStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getConfiguration", {{"", EncodableValue(EncodableMap())}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& GamepadsStubs() {
  static const std::vector<MethodStub> stubs = {
      {"listGamepads", {{"", EncodableValue(EncodableList())}}, EncodableValue()},
      {"hasRumble", {}, EncodableValue(false)},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& ConnectivityStubs() {
  static const std::vector<MethodStub> stubs = {
      {"check",
       {{"", EncodableValue(EncodableList{EncodableValue("ethernet")})}},
       EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& DeviceInfoStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getDeviceInfo", {{"", EncodableValue(EncodableMap())}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& PackageInfoStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getAll", {{"", EncodableValue(EncodableMap())}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& SharedPreferencesStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getAll", {{"", EncodableValue(EncodableMap())}}, EncodableValue()},
      {"", {}, EncodableValue(true)},
  };
  return stubs;
}

const std::vector<MethodStub>& FullscreenWindowStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getScreenSize", {{"", Size(1920, 1080)}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

std::string DataBaseDirectory() {
  static const std::string base = [] {
    const char* albox_data_dir = "ALBOX_DATA_DIR";
    const char* xdg_data_home = "XDG_DATA_HOME";
    const char* home = "HOME";
    const char* candidates[] = {albox_data_dir, xdg_data_home, home};
    for (const char* name : candidates) {
      const char* value = getenv(name);
      if (value && value[0] != '\0') {
        return std::string(value);
      }
    }
    return std::string("/mnt/data/appdata/moonfin");
  }();
  return base;
}

void MakeDirectories(const std::string& path) {
  std::string current;
  for (size_t pos = 0; pos < path.size(); ++pos) {
    if (path[pos] != '/' || pos == 0) {
      current.push_back(path[pos]);
      continue;
    }
    mkdir(current.c_str(), 0700);
    current.push_back(path[pos]);
  }
  mkdir(path.c_str(), 0700);
}

std::string EnsureDirectory(const std::string& name) {
  const std::string path = DataBaseDirectory() + "/" + name;
  MakeDirectories(path);
  return path;
}

EncodableValue PathReply(const std::string& name) {
  return EncodableValue(EnsureDirectory(name));
}

const std::vector<MethodStub>& PathProviderStubs() {
  static const std::vector<MethodStub> stubs = {
      {"getApplicationDocumentsDirectory",
       {{"", PathReply("documents")}},
       EncodableValue()},
      {"getApplicationSupportDirectory",
       {{"", PathReply("support")}},
       EncodableValue()},
      {"getApplicationCacheDirectory",
       {{"", PathReply("cache")}},
       EncodableValue()},
      {"getTemporaryDirectory", {{"", PathReply("tmp")}}, EncodableValue()},
      {"getDownloadsDirectory", {{"", PathReply("downloads")}}, EncodableValue()},
      {"getLibraryDirectory", {{"", PathReply("library")}}, EncodableValue()},
      {"", {}, EncodableValue()},
  };
  return stubs;
}

const std::vector<MethodStub>& NonNullStubs() {
  static const std::vector<MethodStub> stubs = {
      {"", {}, EncodableValue(true)},
  };
  return stubs;
}

const std::vector<MethodStub>& EmptyListStubs() {
  static const std::vector<MethodStub> stubs = {
      {"", {}, EncodableValue(EncodableList())},
  };
  return stubs;
}

const std::vector<MethodStub>& EmptyMapStubs() {
  static const std::vector<MethodStub> stubs = {
      {"", {}, EncodableValue(EncodableMap())},
  };
  return stubs;
}

struct MethodChannelStub {
  const char* name;
  const std::vector<MethodStub>* stubs;
};

const std::vector<MethodChannelStub>& MethodChannels() {
  static const std::vector<MethodChannelStub> channels = {
      {"window_manager", &WindowManagerStubs()},
      {"dev.leanflutter.plugins/screen_retriever", &ScreenRetrieverStubs()},
      {"com.kurenai7968.volume_controller.method", &VolumeControllerStubs()},
      {"com.llfbandit.app_links/messages", &NonNullStubs()},
      {"plugins.it_nomads.com/flutter_secure_storage", &SecureStorageStubs()},
      {"plugins.flutter.io/url_launcher", &UrlLauncherStubs()},
      {"miguelruivo.flutter.plugins.filepicker", &EmptyListStubs()},
      {"dexterous.com/flutter/local_notifications", &LocalNotificationsStubs()},
      {"com.ryanheise.audio_service.client.methods", &EmptyMapStubs()},
      {"com.ryanheise.audio_service.handler.methods", &EmptyMapStubs()},
      {"com.ryanheise.audio_session", &AudioSessionStubs()},
      {"xyz.luan/gamepads", &GamepadsStubs()},
      {"dev.fluttercommunity.plus/connectivity", &ConnectivityStubs()},
      {"dev.fluttercommunity.plus/device_info", &DeviceInfoStubs()},
      {"dev.fluttercommunity.plus/package_info", &PackageInfoStubs()},
      {"plugins.flutter.io/path_provider", &PathProviderStubs()},
      {"plugins.flutter.io/shared_preferences", &SharedPreferencesStubs()},
      {"fullscreen_window", &FullscreenWindowStubs()},
      {"sqlite3_flutter_libs", &NonNullStubs()},
      {"emoji_picker_flutter", &EmptyListStubs()},
      {"emojipicker", &EmptyListStubs()},
      {"com.alexmercerind/media_kit_video", &NonNullStubs()},
      {"com.bbflight.background_downloader", &NonNullStubs()},
      {"com.bbflight.background_downloader.background", &NonNullStubs()},
      {"com.bbflight.background_downloader.callbacks", &NonNullStubs()},
      {"com.bbflight.background_downloader.uriutils", &NonNullStubs()},
      {"flutter.baseflow.com/permissions/methods", &NonNullStubs()},
      {"plugin.csdcorp.com/speech_to_text", &EmptyMapStubs()},
      {"com.pichillilorenzo/flutter_inappwebview_manager", &NonNullStubs()},
      {"com.moonfin/media_store", &EmptyListStubs()},
      {"com.ryanheise.av_audio_session", &EmptyMapStubs()},
      {"moonfin/media3_transmux", &NonNullStubs()},
      {"moonfin/media3_transmux_events", &EmptyListStubs()},
      {"moonfin/media3_video_control", &NonNullStubs()},
      {"moonfin/media3_video_events", &EmptyListStubs()},
      {"moonfin/sf_symbols", &EmptyListStubs()},
      {"plugins.flutter.io/firebase_messaging", &EmptyMapStubs()},
      {"plugins.flutter.io/firebase_messaging_background", &EmptyMapStubs()},
      {"com.moonfin.archive_extract", &EmptyListStubs()},
      {"com.lkrjangid.rar", &EmptyListStubs()},
      {"moonfin/external_player", &NonNullStubs()},
      {"moonfin/hdr_display", &NonNullStubs()},
      {"moonfin/hdr_overlay", &NonNullStubs()},
      {"moonfin/hdr_video", &NonNullStubs()},
      {"moonfin/arcade_sound", &NonNullStubs()},
      {"com.moonfin/hinge", &EmptyMapStubs()},
      {"com.moonfin/native_cast", &EmptyListStubs()},
      {"com.moonfin/native_dlna", &EmptyListStubs()},
      {"org.moonfin.androidtv/platform", &EmptyMapStubs()},
      {"org.moonfin.androidtv/gamepad", &EmptyListStubs()},
  };
  return channels;
}

const std::vector<const char*>& EventChannels() {
  static const std::vector<const char*> channels = {
      "dev.leanflutter.plugins/screen_retriever_event",
      "com.kurenai7968.volume_controller.volume_listener_event",
      "com.llfbandit.app_links/events",
      "plugins.it_nomads.com/flutter_secure_storage/events",
      "miguelruivo.flutter.plugins.filepickerevent",
      "dexterous.com/flutter/local_notifications/actions",
      "dev.fluttercommunity.plus/connectivity_status",
  };
  return channels;
}

class EmptyStreamHandler : public flutter::StreamHandler<EncodableValue> {
 public:
  std::unique_ptr<flutter::StreamHandlerError<EncodableValue>> OnListenInternal(
      const EncodableValue* arguments,
      std::unique_ptr<flutter::EventSink<EncodableValue>>&& events) override {
    return nullptr;
  }

  std::unique_ptr<flutter::StreamHandlerError<EncodableValue>> OnCancelInternal(
      const EncodableValue* arguments) override {
    return nullptr;
  }
};

void RegisterMethodStub(flutter::BinaryMessenger* messenger,
                        const MethodChannelStub& channel) {
  flutter::MethodChannel<EncodableValue> method_channel(
      messenger, channel.name, &flutter::StandardMethodCodec::GetInstance());
  method_channel.SetMethodCallHandler(
      [stubs = channel.stubs](const MethodCall<EncodableValue>& call,
                              std::unique_ptr<MethodResult<EncodableValue>> result) {
        for (const auto& stub : *stubs) {
          if (stub.name[0] != '\0' && stub.name != call.method_name()) {
            continue;
          }
          for (const auto& reply : stub.replies) {
            if (reply.name.empty() || reply.name == call.method_name()) {
              result->Success(reply.value);
              return;
            }
          }
          result->Success(stub.fallback);
          return;
        }
        result->Success();
      });
}

void RegisterEventStub(flutter::BinaryMessenger* messenger,
                       const char* channel_name) {
  flutter::EventChannel<EncodableValue> channel(
      messenger, channel_name, &flutter::StandardMethodCodec::GetInstance());
  channel.SetStreamHandler(std::make_unique<EmptyStreamHandler>());
}

void RegisterPigeonStub(flutter::BinaryMessenger* messenger,
                        const char* channel_name,
                        const flutter::EncodableValue& reply_value) {
  flutter::BasicMessageChannel<EncodableValue> channel(
      messenger, channel_name, &flutter::StandardMessageCodec::GetInstance());
  channel.SetMessageHandler(
      [reply_value](const EncodableValue& message,
                    const flutter::MessageReply<EncodableValue>& reply) {
        reply(reply_value);
      });
}

void RegisterStubPlugins(flutter::BinaryMessenger* messenger) {
  for (const auto& channel : MethodChannels()) {
    RegisterMethodStub(messenger, channel);
  }
  for (const char* channel_name : EventChannels()) {
    RegisterEventStub(messenger, channel_name);
  }
  RegisterPigeonStub(
      messenger,
      "dev.flutter.pigeon.url_launcher_linux.UrlLauncherApi.canLaunchUrl",
      EncodableValue(EncodableList{EncodableValue(false)}));
  RegisterPigeonStub(
      messenger,
      "dev.flutter.pigeon.url_launcher_linux.UrlLauncherApi.launchUrl",
      EncodableValue(EncodableList{EncodableValue()}));
  RegisterPigeonStub(
      messenger,
      "dev.flutter.pigeon.wakelock_plus_platform_interface.WakelockPlusApi.toggle",
      EncodableValue(EncodableList{EncodableValue()}));
  RegisterPigeonStub(
      messenger,
      "dev.flutter.pigeon.wakelock_plus_platform_interface.WakelockPlusApi.isEnabled",
      EncodableValue(EncodableList{
          EncodableValue(EncodableList{EncodableValue(false)})}));
}

}  // namespace

void RegisterPlugins(flutter::PluginRegistry* registry) {
  auto* registrar = flutter::PluginRegistrarManager::GetInstance()
                        ->GetRegistrar<flutter::PluginRegistrar>(
                            registry->GetRegistrarForPlugin("moonfin_video"));
  MoonfinVideoPlugin::RegisterWithRegistrar(registrar);
  RegisterStubPlugins(registrar->messenger());
}
