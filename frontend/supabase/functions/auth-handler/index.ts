import { serve } from "https://deno.land/std@0.168.0/http/server.ts"
import { createClient } from "https://esm.sh/@supabase/supabase-js@2"

const corsHeaders = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type',
}

serve(async (req) => {
  // CORS 처리 (프론트에서 호출할 때 필수!)
  if (req.method === 'OPTIONS') {
    return new Response('ok', { headers: corsHeaders })
  }

  try {
    const supabaseClient = createClient(
      Deno.env.get('SUPABASE_URL') ?? '',
      Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '' // 로그를 남기기 위해 service_role 키 사용
    )

    // 1. 프론트에서 보낸 이메일과 비밀번호 받기
    const { email, password } = await req.json()

    // 2. Supabase Auth로 로그인 시도
    const { data, error } = await supabaseClient.auth.signInWithPassword({
      email,
      password,
    })

    if (error) throw error

    const user = data.user
    const clientIp = req.headers.get("x-forwarded-for")?.split(',')[0] || "unknown"

    // 3. login_logs 테이블에 기록 남기기 (연동 핵심!)
    const { error: logError } = await supabaseClient
      .from('login_logs')
      .insert({
        nurse_id: user.id,          // auth.users의 UUID
        login_user_id: user.email,  // 로그인 아이디(이메일)
        ip_address: clientIp,       // 추출한 IP 주소
        status: 'success'
      })

    if (logError) console.error("로그 기록 실패:", logError)

    // 4. 성공 결과와 세션 정보를 프론트에 반환
    return new Response(JSON.stringify(data), {
      headers: { ...corsHeaders, 'Content-Type': 'application/json' },
      status: 200,
    })

  } catch (error) {
    return new Response(JSON.stringify({ error: error.message }), {
      headers: { ...corsHeaders, 'Content-Type': 'application/json' },
      status: 400,
    })
  }
})