import 'package:flutter/material.dart';
import 'models/auth_models.dart';
import 'screens/app_shell_screen.dart';
import 'screens/auth_screen.dart';
import 'screens/welcome_onboarding_screen.dart';
import 'services/api_service.dart';
import 'services/auth_storage.dart';
import 'theme/app_theme.dart';

void main() {
  runApp(const SmartSoilApp());
}

class SmartSoilApp extends StatelessWidget {
  final AuthStorage? authStorage;
  final bool enableAutoFetch;

  const SmartSoilApp({
    super.key,
    this.authStorage,
    this.enableAutoFetch = true,
  });

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Smart Soil',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme(),
      home: _AuthGate(
        authStorage: authStorage,
        enableAutoFetch: enableAutoFetch,
      ),
    );
  }
}

class _AuthGate extends StatefulWidget {
  final AuthStorage? authStorage;
  final bool enableAutoFetch;

  const _AuthGate({
    this.authStorage,
    this.enableAutoFetch = true,
  });

  @override
  State<_AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<_AuthGate> {
  bool _checkingSession = true;
  bool _showAuth = false;
  bool _authInitialIsRegister = false;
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
      _showAuth = true;
      _authInitialIsRegister = false;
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
      final stillHasAccess = await ApiService.storage.readAccessToken();
      final stillHasRefresh = await ApiService.storage.readRefreshToken();
      final hasOfflineSession =
          (stillHasAccess != null && stillHasAccess.isNotEmpty) ||
              (stillHasRefresh != null && stillHasRefresh.isNotEmpty);
      if (mounted) {
        setState(() {
          _currentUser = hasOfflineSession ? cachedUser : null;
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
      _showAuth = false;
      _authInitialIsRegister = false;
      _authNotice = null;
    });
  }

  void _openAuth({required bool isRegister}) {
    setState(() {
      _showAuth = true;
      _authInitialIsRegister = isRegister;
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
      if (!_showAuth) {
        return WelcomeOnboardingScreen(
          onSkip: () => _openAuth(isRegister: false),
          onLogin: () => _openAuth(isRegister: false),
          onRegister: () => _openAuth(isRegister: true),
        );
      }
      return AuthScreen(
        key: ValueKey<bool>(_authInitialIsRegister),
        initialIsRegister: _authInitialIsRegister,
        initialNotice: _authNotice,
        onBack: () {
          setState(() {
            _showAuth = false;
            _authNotice = null;
          });
        },
        onAuthenticated: (auth) {
          setState(() {
            _currentUser = auth.user;
            _showAuth = false;
            _authNotice = null;
          });
        },
      );
    }

    return AppShellScreen(
      enableAutoFetch: widget.enableAutoFetch,
      currentUser: _currentUser,
      onUserUpdated: (updated) {
        if (mounted) {
          setState(() => _currentUser = updated);
        }
      },
      onLogout: _handleLogout,
    );
  }
}
