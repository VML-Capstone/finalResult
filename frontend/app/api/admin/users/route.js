import { createClient } from '@supabase/supabase-js';
import { NextResponse } from 'next/server';

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
const supabaseServiceKey = process.env.SUPABASE_SERVICE_ROLE_KEY;

async function isAdmin(request) {
    const supabase = createClient(
        process.env.NEXT_PUBLIC_SUPABASE_URL,
        process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY
    );
    const authHeader = request.headers.get('Authorization');
    if (!authHeader) return false;
    const token = authHeader.replace('Bearer ', '');
    const { data: { user }, error } = await supabase.auth.getUser(token);
    if (error || !user) return false;

    // Check nurses table (most likely to have admin)
    const { data: nurse, error: nurseError } = await supabase
        .from('nurses')
        .select('role')
        .eq('id', user.id)
        .single();
    if (!nurseError && nurse?.role === 'admin') return true;

    // Check doctors table
    const { data: doctor, error: doctorError } = await supabase
        .from('doctors')
        .select('role')
        .eq('id', user.id)
        .single();
    if (!doctorError && doctor?.role === 'admin') return true;

    return false;
}

export async function GET(request) {
    if (!(await isAdmin(request))) {
        return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const supabase = createClient(supabaseUrl, supabaseServiceKey);
    
    // Fetch nurses
    const { data: nurses, error: nursesError } = await supabase
        .from('nurses')
        .select('*');
    if (nursesError) {
        return NextResponse.json({ error: nursesError.message }, { status: 500 });
    }

    // Fetch doctors
    const { data: doctors, error: doctorsError } = await supabase
        .from('doctors')
        .select('*');
    if (doctorsError) {
        return NextResponse.json({ error: doctorsError.message }, { status: 500 });
    }

    // Dedup by ID, preferring doctor info if it exists
    const usersMap = new Map();
    
    nurses.forEach(n => {
        usersMap.set(n.id, { ...n, userType: 'nurse' });
    });
    
    doctors.forEach(d => {
        // If they are in both, label as doctor but they have nurse record too
        usersMap.set(d.id, { ...d, userType: 'doctor' });
    });

    const combinedUsers = Array.from(usersMap.values()).sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

    return NextResponse.json(combinedUsers);
}

export async function POST(request) {
    if (!(await isAdmin(request))) {
        return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const supabase = createClient(supabaseUrl, supabaseServiceKey);
    const { email, password, name, phone, role, department, userType } = await request.json();
    if (!email || !password) {
        return NextResponse.json({ error: 'Email and password are required' }, { status: 400 });
    }
    const { data: authData, error: authError } = await supabase.auth.admin.createUser({
        email,
        password,
        email_confirm: true,
    });
    if (authError) {
        return NextResponse.json({ error: authError.message }, { status: 400 });
    }
    const userId = authData.user.id;
    
    const userData = {
        id: userId,
        email: email,
        name: name || '',
        phone: phone || '',
        role: role || 'viewer',
        department: department || '',
    };

    // ALWAYS insert into nurses table to ensure RLS policies (which check nurses) work
    const { error: nurseError } = await supabase
        .from('nurses')
        .insert(userData);
        
    if (nurseError) {
        await supabase.auth.admin.deleteUser(userId);
        return NextResponse.json({ error: nurseError.message }, { status: 500 });
    }

    // If userType is doctor, ALSO insert into doctors table for specific associations
    if (userType === 'doctor') {
        const { error: doctorError } = await supabase
            .from('doctors')
            .insert(userData);
        if (doctorError) {
            // If doctor insert fails, we already have them in nurses, 
            // but for consistency we might want to cleanup. 
            // However, usually it shouldn't fail if nurses succeeded.
            console.error('Doctor table sync failed:', doctorError.message);
        }
    }

    return NextResponse.json({ message: 'User created successfully', user: authData.user });
}

export async function PATCH(request) {
    if (!(await isAdmin(request))) {
        return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const supabase = createClient(supabaseUrl, supabaseServiceKey);
    const { userId, newPassword } = await request.json();

    if (!userId || !newPassword) {
        return NextResponse.json({ error: 'User ID and new password are required' }, { status: 400 });
    }

    const { error } = await supabase.auth.admin.updateUserById(
        userId,
        { password: newPassword }
    );

    if (error) {
        return NextResponse.json({ error: error.message }, { status: 500 });
    }

    return NextResponse.json({ message: 'Password reset successfully' });
}

export async function DELETE(request) {
    if (!(await isAdmin(request))) {
        return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
    }
    const supabase = createClient(supabaseUrl, supabaseServiceKey);
    const { searchParams } = new URL(request.url);
    const userId = searchParams.get('id');
    if (!userId) {
        return NextResponse.json({ error: 'User ID is required' }, { status: 400 });
    }
    const { error: authError } = await supabase.auth.admin.deleteUser(userId);
    if (authError && authError.status !== 404) {
        return NextResponse.json({ error: authError.message }, { status: 500 });
    }
    
    // Attempt to delete from both tables
    await supabase.from('nurses').delete().eq('id', userId);
    await supabase.from('doctors').delete().eq('id', userId);

    return NextResponse.json({ message: 'User deleted successfully' });
}
