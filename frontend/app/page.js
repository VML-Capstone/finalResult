"use client";
import React, { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { supabase } from '../utils/supabase';
import './login.css';

export default function LoginPage() {
    const router = useRouter();
    const [userid, setUserid] = useState('');
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);
    const [splashPhase, setSplashPhase] = useState('hidden');

    useEffect(() => {
        if (!sessionStorage.getItem('antilia_splash_shown')) {
            setSplashPhase('assembling');
            setTimeout(() => setSplashPhase('assembled'), 1400);
            setTimeout(() => setSplashPhase('fading'), 4000);
            setTimeout(() => {
                setSplashPhase('hidden');
                sessionStorage.setItem('antilia_splash_shown', '1');
            }, 5000);
        }
    }, []);

    const handleLogin = async (e) => {
        e.preventDefault();
        setError('');
        setLoading(true);

        try {
            // "관리자가 입력한 아이디만 접근할 수 있게 할거야" -> Supabase Auth는 이메일 형식을 주로 사용하므로
            // 이메일 형식이 아닐 경우 가상의 도메인을 붙여서 인증을 시도합니다.
            const loginEmail = userid.includes('@') ? userid : `${userid}@hospital.com`;

            const { data, error: authError } = await supabase.auth.signInWithPassword({
                email: loginEmail,
                password: password,
            });

            if (authError) {
                throw authError;
            }

            // 로그인 성공 시 API 루트를 호출하여 IP와 함께 로그를 남깁니다.
            const user = data.user;
            await fetch('/api/login-log', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    nurse_id: user.id,
                    login_user_id: userid
                })
            });

            router.push('/home');
        } catch (err) {
            console.error('Login error:', err);
            setError(err.message || '로그인에 실패했습니다.');
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="login-container">
            {splashPhase !== 'hidden' && (
                <div className={`splash-overlay splash-${splashPhase}`}>
                    <div className="splash-logo-wrap">
                        <img src="/logo-neulbom.png" className="logo-piece logo-piece-1" alt="" />
                        <img src="/logo-neulbom.png" className="logo-piece logo-piece-2" alt="" />
                        <img src="/logo-neulbom.png" className="logo-piece logo-piece-3" alt="" />
                        <div className="splash-impact" />
                    </div>
                    <div className="splash-text">
                        <h1 className="splash-title">늘봄</h1>
                        <p className="splash-subtitle">스마트 요양병원 모니터링 시스템</p>
                    </div>
                </div>
            )}
            {/* 백그라운드 효과 영역 */}
            <div className="bg-shape bg-shape-1"></div>
            <div className="bg-shape bg-shape-2"></div>
            <div className="bg-shape bg-shape-3"></div>

            <main className="login-card">
                <div className="login-header">
                    <h1 className="main-title">로그인</h1>
                    {error && <p className="error-message" style={{ color: '#ff4d4d', marginTop: '10px' }}>{error}</p>}
                </div>

                <form className="login-form" onSubmit={handleLogin}>
                    <div className="input-group">
                        <input 
                            type="text" 
                            id="userid" 
                            name="userid" 
                            placeholder="사용자 아이디" 
                            required 
                            autoComplete="off"
                            value={userid}
                            onChange={(e) => setUserid(e.target.value)}
                        />
                    </div>

                    <div className="input-group">
                        <input 
                            type="password" 
                            id="password" 
                            name="password" 
                            placeholder="비밀번호" 
                            required 
                            value={password}
                            onChange={(e) => setPassword(e.target.value)}
                        />
                    </div>

                    <div className="action-group">
                        <label className="checkbox-container">
                            <input type="checkbox" name="saveid" />
                            <span className="checkmark"></span>
                            <span className="checkbox-label">아이디 저장</span>
                        </label>
                    </div>

                    <button type="submit" className="login-btn" disabled={loading}>
                        {loading ? '로그인 중...' : '로그인'}
                    </button>
                    </form>
                    </main>
                    </div>
                    );
                    }

