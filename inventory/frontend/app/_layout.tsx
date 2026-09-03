import React, { useEffect } from 'react';
import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import SplashScreenProvider from './SplashScreenProvider';
import { ThemeProvider } from '../contexts/ThemeContext';
import { MasterDataProvider } from '../contexts/MasterDataContext';
import { OutboxProvider } from '../contexts/OutboxContext';
import storage from '../utils/storage';
import { sendHeartbeat } from '../lib/api';

/**
 * Invisible background component that pulses the Access Hub presence endpoint
 * every 25 seconds when a user is authenticated.
 */
function HeartbeatManager() {
  useEffect(() => {
    const pulse = async () => {
      try {
        const raw = await storage.getItem('user');
        if (raw) {
          const user = JSON.parse(raw);
          const name = user?.name || user?.employee_name || user?.username;
          if (name) {
            sendHeartbeat(name);
          }
        }
      } catch {
        // Silently catch errors so presence never interrupts the app
      }
    };

    // Initial pulse on mount
    pulse();

    // Pulse every 25 seconds
    const intervalId = setInterval(pulse, 25000);

    // Refresh presence immediately whenever mobile tab returns to foreground
    const handleVisibilityChange = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        pulse();
      }
    };

    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('visibilitychange', handleVisibilityChange);
    }

    return () => {
      clearInterval(intervalId);
      if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener('visibilitychange', handleVisibilityChange);
      }
    };
  }, []);

  return null;
}

export default function RootLayout() {
  return (
    <ThemeProvider>
      <MasterDataProvider>
        <OutboxProvider>
          <SplashScreenProvider>
            <HeartbeatManager />
            <StatusBar style="auto" />
            <Stack screenOptions={{ headerShown: false }}>
              <Stack.Screen name="auth/login" options={{ headerShown: false }} />
              <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
              <Stack.Screen name="transactions" options={{ headerShown: false }} />
            </Stack>
          </SplashScreenProvider>
        </OutboxProvider>
      </MasterDataProvider>
    </ThemeProvider>
  );
}
