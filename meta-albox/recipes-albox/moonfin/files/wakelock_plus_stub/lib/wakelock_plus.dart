import 'package:wakelock_plus_platform_interface/wakelock_plus_platform_interface.dart';

export 'package:wakelock_plus_platform_interface/wakelock_plus_platform_interface.dart';

class WakelockPlus {
  static Future<void> enable() => toggle(enable: true);

  static Future<void> disable() => toggle(enable: false);

  static Future<void> toggle({required bool enable}) =>
      WakelockPlusPlatformInterface.instance.toggle(enable: enable);

  static Future<bool> get enabled =>
      WakelockPlusPlatformInterface.instance.enabled;
}

class WakelockPlusLinuxPlugin extends WakelockPlusPlatformInterface {
  static void registerWith() {
    WakelockPlusPlatformInterface.instance = WakelockPlusLinuxPlugin();
  }

  bool _enabled = false;

  @override
  Future<void> toggle({required bool enable}) async {
    _enabled = enable;
  }

  @override
  Future<bool> get enabled async => _enabled;
}
