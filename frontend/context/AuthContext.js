"use client";
import React, { createContext, useContext, useEffect, useState } from 'react';
import { supabase } from '@/utils/supabase';
import { useRouter } from 'next/navigation';

const AuthContext = createContext();

export const AuthProvider = ({ children }) => {
    const [user, setUser] = useState(null);
    const [role, setRole] = useState(null);
    const [loading, setLoading] = useState(true);
    const router = useRouter();

    useEffect(() => {
        let isMounted = true;

        const fetchUserAndRole = async (session) => {
            if (!session || !session.user) {
                if (isMounted) {
                    setUser(null);
                    setRole(null);
                    setLoading(false);
                }
                return;
            }

            try {
                // Use getUser() to verify the session with the server for better security
                const { data: { user: currentUser }, error: userError } = await supabase.auth.getUser();
                
                if (userError || !currentUser) {
                    if (isMounted) {
                        setUser(null);
                        setRole(null);
                        setLoading(false);
                    }
                    return;
                }

                let currentRole = 'viewer'; 

                // Fetch role from the nurses table
                const { data: nurseData, error: nurseError } = await supabase
                    .from('nurses')
                    .select('role')
                    .eq('id', currentUser.id)
                    .single();
                
                if (!nurseError && nurseData && nurseData.role) {
                    currentRole = nurseData.role;
                } else {
                    // Fetch role from the doctors table
                    const { data: doctorData, error: doctorError } = await supabase
                        .from('doctors')
                        .select('role')
                        .eq('id', currentUser.id)
                        .single();

                    if (!doctorError && doctorData && doctorData.role) {
                        currentRole = doctorData.role;
                    }
                }

                if (isMounted) {
                    setUser(currentUser);
                    setRole(currentRole);
                    setLoading(false);
                }
            } catch (err) {
                console.error("Error fetching user or role:", err);
                if (isMounted) {
                    setLoading(false);
                }
            }
        };

        // Check active sessions and sets the user
        supabase.auth.getSession().then(({ data: { session } }) => {
            fetchUserAndRole(session);
        });

        // Listen for changes on auth state (sign in, sign out, etc.)
        const { data: { subscription } } = supabase.auth.onAuthStateChange(async (event, session) => {
            fetchUserAndRole(session);
            if (event === 'SIGNED_OUT') {
                // Force a hard refresh to clear client-side cache and ensure redirect
                router.refresh(); 
            }
        });

        return () => {
            isMounted = false;
            subscription.unsubscribe();
        };
    }, [router]);

    return (
        <AuthContext.Provider value={{ user, role, loading }}>
            {children}
        </AuthContext.Provider>
    );
};

export const useAuth = () => {
    return useContext(AuthContext);
};
