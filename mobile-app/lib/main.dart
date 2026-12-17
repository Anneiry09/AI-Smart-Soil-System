import 'package:flutter/material.dart';
import 'models/auth_models.dart';
import 'screens/app_shell_screen.dart';
import 'screens/auth_screen.dart';
import 'services/api_service.dart';
import 'services/auth_storage.dart';
import 'theme/app_theme.dart';

void main() {
  runApp(const SmartSoilApp());
}

class SmartSoilApp extends StatelessWidget {
  final AuthStorage? authStorage;

  const SmartSoilApp({super.key, this.authStorage});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Smart Soil',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme(),
      home: _AuthGate(authStorage: authStorage),
    );
  }
}

class _AuthGate extends StatefulWidget {
  final AuthStorage? authStorage;

  const _AuthGate({this.authStorage});

  @override
  State<_AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<_AuthGate> {
  bool _checkingSession = true;
  AuthUser? _currentUser;
  String? _authNotice;

  @override
  void initState() {
    super.initState();
    ApiService.configureAuth(
      storage: widget.authStorage,
      onUnauthorized: _handleUnauthorized,
    );
    _restoreSession();
  }

  void _handleUnauthorized() {
    if (!mounted) return;
    setState(() {
      _currentUser = null;
      _checkingSession = false;
      _authNotice = 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.';
    });
  }

  Future<void> _restoreSession() async {
    final access = await ApiService.storage.readAccessToken();
    final refresh = await ApiService.storage.readRefreshToken();
    if ((access == null || access.isEmpty) &&
        (refresh == null || refresh.isEmpty)) {
      if (mounted) {
        setState(() {
          _currentUser = null;
          _checkingSession = false;
        });
      }
      return;
    }
    try {
      final user = await ApiService.fetchCurrentUser();
      if (mounted) {
        setState(() {
          _currentUser = user;
          _authNotice = null;
          _checkingSession = false;
        });
      }
    } catch (_) {
      final cachedUser = await ApiService.storage.readUser();
      final stillHasToken = await ApiService.storage.readAccessToken();
      if (mounted) {
        setState(() {
          _currentUser =
              (stillHasToken != null && stillHasToken.isNotEmpty) ? cachedUser : null;
          _checkingSession = false;
        });
      }
    }
  }

  Future<void> _handleLogout() async {
    await ApiService.logout();
    if (!mounted) return;
    setState(() {
      _currentUser = null;
      _authNotice = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_checkingSession) {
      return const Scaffold(
        backgroundColor: AppColors.canvas,
        body: Center(
          child: CircularProgressIndicator(color: AppColors.botanical),
        ),
      );
    }

    if (_currentUser == null) {
      return AuthScreen(
        initialNotice: _authNotice,
        onAuthenticated: (auth) {
          setState(() {
            _currentUser = auth.user;
            _authNotice = null;
          });
        },
      );
    }

    return AppShellScreen(
      currentUser: _currentUser,
      onLogout: _handleLogout,
    );
  }
}
