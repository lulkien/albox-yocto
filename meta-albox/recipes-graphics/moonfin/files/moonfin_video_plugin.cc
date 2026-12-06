#include "moonfin_video_plugin.h"

#include <flutter/basic_message_channel.h>
#include <flutter/binary_messenger.h>
#include <flutter/encodable_value.h>
#include <flutter/method_channel.h>
#include <flutter/plugin_registrar.h>
#include <flutter/standard_method_codec.h>
#include <flutter/texture_registrar.h>

#include <mpv/client.h>
#include <mpv/render.h>

#include <algorithm>
#include <cstring>
#include <iostream>
#include <utility>

namespace {

constexpr char kChannelName[] = "com.moonfin/media_kit_video";

}  // namespace

void MoonfinVideoPlugin::RegisterWithRegistrar(
    flutter::PluginRegistrar* registrar) {
  auto plugin = std::make_unique<MoonfinVideoPlugin>(
      registrar->texture_registrar());
  auto channel = std::make_unique<flutter::MethodChannel<
      flutter::EncodableValue>>(
      registrar->messenger(), kChannelName,
      &flutter::StandardMethodCodec::GetInstance());

  channel->SetMethodCallHandler(
      [plugin_pointer = plugin.get()](const auto& call, auto result) {
        if (call.method_name() == "create") {
          auto args = std::get_if<flutter::EncodableMap>(call.arguments());
          std::string url;
          if (args) {
            auto it = args->find(flutter::EncodableValue("uri"));
            if (it != args->end()) {
              auto* value = std::get_if<std::string>(&it->second);
              if (value) {
                url = *value;
              }
            }
          }
          plugin_pointer->Open(url);
          result->Success(plugin_pointer->texture_id_);
        } else if (call.method_name() == "pause") {
          plugin_pointer->Pause();
          result->Success(true);
        } else if (call.method_name() == "play") {
          plugin_pointer->Resume();
          result->Success(true);
        } else {
          result->NotImplemented();
        }
      });

  registrar->AddPlugin(std::move(plugin));
}

MoonfinVideoPlugin::MoonfinVideoPlugin(
    flutter::TextureRegistrar* textures)
    : textures_(textures) {}

MoonfinVideoPlugin::~MoonfinVideoPlugin() {
  if (texture_id_ >= 0) {
    textures_->UnregisterTexture(texture_id_);
  }
  if (render_) {
    mpv_render_context_free(render_);
  }
  if (mpv_) {
    mpv_terminate_destroy(mpv_);
  }
}

void MoonfinVideoPlugin::Open(const std::string& url) {
  std::lock_guard<std::mutex> lock(mutex_);
  if (mpv_) {
    mpv_terminate_destroy(mpv_);
    mpv_ = nullptr;
  }
  mpv_ = mpv_create();
  if (!mpv_) {
    std::cerr << "MoonfinVideoPlugin: mpv_create failed" << std::endl;
    return;
  }
  mpv_set_option_string(mpv_, "vo", "libmpv");
  mpv_set_option_string(mpv_, "ao", "alsa");
  mpv_set_option_string(mpv_, "hwdec", "no");
  mpv_set_option_string(mpv_, "demuxer-max-bytes", "32MiB");
  mpv_set_option_string(mpv_, "demuxer-max-back-bytes", "16MiB");
  mpv_set_option_string(mpv_, "ytdl", "no");
  mpv_set_option_string(mpv_, "terminal", "no");
  if (mpv_initialize(mpv_) < 0) {
    std::cerr << "MoonfinVideoPlugin: mpv_initialize failed" << std::endl;
    mpv_terminate_destroy(mpv_);
    mpv_ = nullptr;
    return;
  }

  const char* software = MPV_RENDER_API_TYPE_SW;
  mpv_render_param params[] = {
      {MPV_RENDER_PARAM_API_TYPE, const_cast<char*>(software)},
      {MPV_RENDER_PARAM_INVALID, nullptr},
  };
  if (mpv_render_context_create(&render_, mpv_, params) < 0) {
    std::cerr << "MoonfinVideoPlugin: mpv_render_context_create failed"
              << std::endl;
    render_ = nullptr;
  }

  texture_ = std::make_unique<flutter::TextureVariant>(
      flutter::PixelBufferTexture([this](size_t width, size_t height) {
        return CopyBuffer(width, height);
      }));
  texture_id_ = textures_->RegisterTexture(texture_.get());

  if (!url.empty()) {
    const char* argv[] = {"loadfile", url.c_str(), "replace", nullptr};
    mpv_command(mpv_, argv);
    mpv_set_property_string(mpv_, "pause", "no");
  }
}

const FlutterDesktopPixelBuffer* MoonfinVideoPlugin::CopyBuffer(
    size_t width, size_t height) {
  std::lock_guard<std::mutex> lock(mutex_);
  if (!render_ || width == 0 || height == 0) {
    return nullptr;
  }
  static FlutterDesktopPixelBuffer buffer{};
  int size[2] = {static_cast<int>(width), static_cast<int>(height)};
  char format[] = "rgb0";
  size_t stride = width * 4;
  pixels_.resize(stride * height);
  mpv_render_param params[] = {
      {MPV_RENDER_PARAM_SW_SIZE, size},
      {MPV_RENDER_PARAM_SW_FORMAT, format},
      {MPV_RENDER_PARAM_SW_STRIDE, &stride},
      {MPV_RENDER_PARAM_SW_POINTER, pixels_.data()},
      {MPV_RENDER_PARAM_INVALID, nullptr},
  };
  if (mpv_render_context_render(render_, params) < 0) {
    return nullptr;
  }
  buffer.buffer = pixels_.data();
  buffer.width = width;
  buffer.height = height;
  return &buffer;
}

void MoonfinVideoPlugin::Pause() {
  std::lock_guard<std::mutex> lock(mutex_);
  if (mpv_) {
    mpv_set_property_string(mpv_, "pause", "yes");
  }
}

void MoonfinVideoPlugin::Resume() {
  std::lock_guard<std::mutex> lock(mutex_);
  if (mpv_) {
    mpv_set_property_string(mpv_, "pause", "no");
  }
}
