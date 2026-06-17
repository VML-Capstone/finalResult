import { NextResponse } from 'next/server';
import { createClient } from '@supabase/supabase-js';

export async function POST(request) {
  try {
    const body = await request.json();
    const { nurse_id, login_user_id } = body;

    // IP 주소 추출 (서버 사이드라 헤더에서 읽음)
    const forwarded = request.headers.get('x-forwarded-for');
    const ip_address = forwarded ? forwarded.split(',')[0].trim()
                     : request.headers.get('x-real-ip')
                     || '127.0.0.1';

    // Service Role 키 사용 → RLS 완전 우회하여 login_logs 삽입 가능
    const supabase = createClient(
      process.env.NEXT_PUBLIC_SUPABASE_URL,
      process.env.SUPABASE_SERVICE_ROLE_KEY
    );

    // Check if the ID belongs to a nurse
    const { data: nurseData } = await supabase
      .from('nurses')
      .select('id')
      .eq('id', nurse_id)
      .single();

    let validUserId = nurseData ? nurse_id : null;

    // If not a nurse, check if it belongs to a doctor
    if (!validUserId) {
        const { data: doctorData } = await supabase
          .from('doctors')
          .select('id')
          .eq('id', nurse_id)
          .single();
        if (doctorData) {
            validUserId = nurse_id;
        }
    }

    const { error } = await supabase
      .from('login_logs')
      .insert({
        nurse_id: validUserId, // nurse_id column is used for both roles as a general user reference
        login_user_id,          // 입력한 아이디 문자열
        ip_address,             // 접속 IP
        status: 'success'
      });

    if (error) {
      console.error('login_log 기록 실패:', error);
      return NextResponse.json({ error: error.message }, { status: 500 });
    }

    return NextResponse.json({ success: true });
  } catch (err) {
    console.error('서버 오류 (login-log):', err);
    return NextResponse.json({ error: 'Internal Server Error' }, { status: 500 });
  }
}
