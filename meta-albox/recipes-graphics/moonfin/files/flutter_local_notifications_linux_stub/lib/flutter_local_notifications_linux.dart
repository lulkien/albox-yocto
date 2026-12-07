import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter_local_notifications_platform_interface/flutter_local_notifications_platform_interface.dart';

export 'package:flutter_local_notifications_platform_interface/flutter_local_notifications_platform_interface.dart';

class LinuxFlutterLocalNotificationsPlugin
    extends FlutterLocalNotificationsPlatform {
  static void registerWith() {
    FlutterLocalNotificationsPlatform.instance =
        LinuxFlutterLocalNotificationsPlugin();
  }

  @override
  Future<bool?> initialize({
    required LinuxInitializationSettings settings,
    DidReceiveNotificationResponseCallback? onDidReceiveNotificationResponse,
  }) async => true;

  @override
  Future<void> show({
    required int id,
    String? title,
    String? body,
    String? payload,
    LinuxNotificationDetails? notificationDetails,
  }) async {}

  @override
  Future<void> cancel({required int id}) async {}

  @override
  Future<void> cancelAll() async {}

  Future<LinuxServerCapabilities> getCapabilities() async =>
      const LinuxServerCapabilities(
        otherCapabilities: <String>{},
        body: false,
        bodyHyperlinks: false,
        bodyImages: false,
        bodyMarkup: false,
        iconMulti: false,
        iconStatic: false,
        persistence: false,
        sound: false,
        actions: false,
        actionIcons: false,
      );

  Future<Map<int, int>> getSystemIdMap() async => <int, int>{};
}

class LinuxInitializationSettings {
  const LinuxInitializationSettings({
    required this.defaultActionName,
    this.defaultIcon,
    this.defaultSound,
    this.defaultSuppressSound = false,
  });

  final String defaultActionName;
  final LinuxNotificationIcon? defaultIcon;
  final LinuxNotificationSound? defaultSound;
  final bool defaultSuppressSound;
}

class LinuxNotificationDetails {
  const LinuxNotificationDetails({
    this.icon,
    this.sound,
    this.category,
    this.urgency,
    this.timeout = const LinuxNotificationTimeout.systemDefault(),
    this.resident = false,
    this.suppressSound = false,
    this.transient = false,
    this.location,
    this.defaultActionName,
    this.customHints,
    this.actions = const <LinuxNotificationAction>[],
    this.actionKeyAsIconName = false,
  });

  final LinuxNotificationIcon? icon;
  final LinuxNotificationSound? sound;
  final LinuxNotificationCategory? category;
  final LinuxNotificationUrgency? urgency;
  final LinuxNotificationTimeout timeout;
  final bool resident;
  final bool suppressSound;
  final bool transient;
  final LinuxNotificationLocation? location;
  final String? defaultActionName;
  final List<LinuxNotificationCustomHint>? customHints;
  final List<LinuxNotificationAction> actions;
  final bool actionKeyAsIconName;
}

@immutable
class LinuxServerCapabilities {
  const LinuxServerCapabilities({
    required this.otherCapabilities,
    required this.body,
    required this.bodyHyperlinks,
    required this.bodyImages,
    required this.bodyMarkup,
    required this.iconMulti,
    required this.iconStatic,
    required this.persistence,
    required this.sound,
    required this.actions,
    required this.actionIcons,
  });

  final Set<String> otherCapabilities;
  final bool body;
  final bool bodyHyperlinks;
  final bool bodyImages;
  final bool bodyMarkup;
  final bool iconMulti;
  final bool iconStatic;
  final bool persistence;
  final bool sound;
  final bool actions;
  final bool actionIcons;
}

abstract class LinuxNotificationSound {
  Object get content;
  LinuxSoundType get type;
}

class AssetsLinuxSound extends LinuxNotificationSound {
  AssetsLinuxSound(this.relativePath);

  final String relativePath;

  @override
  Object get content => relativePath;

  @override
  LinuxSoundType get type => LinuxSoundType.assets;
}

class ThemeLinuxSound extends LinuxNotificationSound {
  ThemeLinuxSound(this.name);

  final String name;

  @override
  Object get content => name;

  @override
  LinuxSoundType get type => LinuxSoundType.theme;
}

class LinuxNotificationAction {
  const LinuxNotificationAction({required this.key, required this.label});

  final String key;
  final String label;
}

abstract class LinuxNotificationIcon {
  Object get content;
  LinuxIconType get type;
}

class AssetsLinuxIcon extends LinuxNotificationIcon {
  AssetsLinuxIcon(this.relativePath);

  final String relativePath;

  @override
  Object get content => relativePath;

  @override
  LinuxIconType get type => LinuxIconType.assets;
}

class ByteDataLinuxIcon extends LinuxNotificationIcon {
  ByteDataLinuxIcon(this.iconData);

  final LinuxRawIconData iconData;

  @override
  Object get content => iconData;

  @override
  LinuxIconType get type => LinuxIconType.byteData;
}

class ThemeLinuxIcon extends LinuxNotificationIcon {
  ThemeLinuxIcon(this.name);

  final String name;

  @override
  Object get content => name;

  @override
  LinuxIconType get type => LinuxIconType.theme;
}

class FilePathLinuxIcon extends LinuxNotificationIcon {
  FilePathLinuxIcon(this.path);

  final String path;

  @override
  Object get content => path;

  @override
  LinuxIconType get type => LinuxIconType.filePath;
}

class LinuxRawIconData {
  LinuxRawIconData({
    required this.data,
    required this.width,
    required this.height,
    int? rowStride,
    this.bitsPerSample = 8,
    this.channels = 3,
    this.hasAlpha = false,
  }) : rowStride = rowStride ?? ((width * channels * bitsPerSample) / 8).ceil();

  final Uint8List data;
  final int width;
  final int height;
  final int rowStride;
  final int bitsPerSample;
  final int channels;
  final bool hasAlpha;
}

enum LinuxNotificationCategory {
  device('device'),
  deviceAdded('device.added'),
  deviceError('device.error'),
  deviceRemoved('device.removed'),
  email('email'),
  emailArrived('email.arrived'),
  emailBounced('email.bounced'),
  im('im'),
  imError('im.error'),
  imReceived('im.received'),
  network('network'),
  networkConnected('network.connected'),
  networkDisconnected('network.disconnected'),
  networkError('network.error'),
  presence('presence'),
  presenceOffile('presence.offline'),
  presenceOnline('presence.online'),
  transfer('transfer'),
  transferComplete('transfer.complete'),
  transferError('transfer.error');

  const LinuxNotificationCategory(this.name);

  final String name;
}

enum LinuxNotificationUrgency { low, normal, critical }

enum LinuxIconType { assets, byteData, theme, filePath }

enum LinuxSoundType { assets, theme }

enum LinuxHintValueType {
  array,
  boolean,
  byte,
  dict,
  double,
  int16,
  int32,
  int64,
  string,
  struct,
  uint16,
  uint32,
  uint64,
  variant,
}

@immutable
class LinuxNotificationLocation {
  const LinuxNotificationLocation(this.x, this.y);

  final int x;
  final int y;
}

@immutable
class LinuxNotificationTimeout {
  const LinuxNotificationTimeout(this.value);

  LinuxNotificationTimeout.fromDuration(Duration duration)
    : value = duration.inMilliseconds;

  const LinuxNotificationTimeout.systemDefault() : value = -1;

  const LinuxNotificationTimeout.expiresNever() : value = 0;

  final int value;
}

class LinuxNotificationCustomHint<T> {
  const LinuxNotificationCustomHint({required this.name, required this.value});

  final String name;
  final T value;
}
