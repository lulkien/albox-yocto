import 'dart:async';
import 'dart:io';

import 'package:collection/collection.dart';
import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';

export 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart'
    show ConnectivityResult;

extension ConnectivityResultListX on List<ConnectivityResult> {
  bool get hasConnectivity =>
      !(length == 1 && first == ConnectivityResult.none);
}

class Connectivity {
  factory Connectivity() {
    _singleton ??= Connectivity._();
    return _singleton!;
  }

  Connectivity._();

  static Connectivity? _singleton;

  Stream<List<ConnectivityResult>> get onConnectivityChanged =>
      ConnectivityPlatform.instance.onConnectivityChanged.distinct((a, b) => a.equals(b));

  Future<List<ConnectivityResult>> checkConnectivity() =>
      ConnectivityPlatform.instance.checkConnectivity();
}

class ConnectivityPlusLinuxPlugin extends ConnectivityPlatform {
  static void registerWith() {
    ConnectivityPlatform.instance = ConnectivityPlusLinuxPlugin();
  }

  final StreamController<List<ConnectivityResult>> _controller =
      StreamController<List<ConnectivityResult>>.broadcast(sync: true);

  @override
  Future<List<ConnectivityResult>> checkConnectivity() async {
    try {
      final interfaces = await NetworkInterface.list(
        includeLoopback: false,
        type: InternetAddressType.any,
      );
      if (interfaces.isEmpty) {
        return [ConnectivityResult.none];
      }
      final results = <ConnectivityResult>{};
      for (final interface in interfaces) {
        if (interface.name.startsWith('wl')) {
          results.add(ConnectivityResult.wifi);
        } else if (interface.name.startsWith('en')) {
          results.add(ConnectivityResult.ethernet);
        } else if (interface.name.startsWith('ppp')) {
          results.add(ConnectivityResult.mobile);
        } else {
          results.add(ConnectivityResult.other);
        }
      }
      return results.toList();
    } on SocketException {
      return [ConnectivityResult.none];
    } on OSError {
      return [ConnectivityResult.none];
    }
  }

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => _controller.stream;
}
