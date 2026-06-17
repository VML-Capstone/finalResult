"use client";
import { useEffect } from 'react';
import { useRouter, usePathname } from 'next/navigation';
import { useAuth } from '@/context/AuthContext';

export default function AuthGuard({ children }) {
    const { user, loading } = useAuth();
    const router = useRouter();
    const pathname = usePathname();

    // Define public routes
    const isPublicPath = pathname === '/';

    useEffect(() => {
        if (!loading) {
            if (!user && !isPublicPath) {
                console.log(`[AuthGuard] Unauthorized access to ${pathname}, redirecting to /`);
                router.replace('/');
            } else if (user && isPublicPath) {
                console.log(`[AuthGuard] Already logged in, redirecting to /home`);
                router.replace('/home');
            }
        }
    }, [user, loading, isPublicPath, router, pathname]);

    // 1. While loading session, show loading screen
    if (loading) {
        return (
            <div style={{ 
                height: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center',
                backgroundColor: '#f5f7fa', color: '#64748b', fontSize: '1.1rem', fontWeight: '500'
            }}>
                인증 정보 확인 중...
            </div>
        );
    }

    // 2. If not logged in and on a protected route, render NOTHING
    // This is the critical part to prevent "flashing" or bypass
    if (!user && !isPublicPath) {
        return null; 
    }

    // 3. If logged in and on the login page, render NOTHING (will redirect)
    if (user && isPublicPath) {
        return null;
    }

    // 4. Authorized state
    return <>{children}</>;
}
