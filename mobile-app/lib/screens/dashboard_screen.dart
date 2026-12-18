import 'package:flutter/material.dart';
import '../models/auth_models.dart';
import 'app_shell_screen.dart';

/// Điểm vào tương thích, chuyển tiếp tới AppShellScreen 4 tab.
class DashboardScreen extends StatelessWidget {
  final AuthUser? currentUser;
  final VoidCallback? onLogout;

  const DashboardScreen({
    super.key,
    this.currentUser,
    this.onLogout,
  });

  @override
  Widget build(BuildContext context) {
    return AppShellScreen(
      currentUser: currentUser,
      onLogout: onLogout,
    );
  }
}
