-- =============================================================================
-- General-KB 初始账号种子数据 (data/server/auth.db)
-- 默认初始密码均为 123456（scrypt 加盐哈希），首次登录强制修改密码
-- 幂等执行：仅当 users 表中不存在对应账号时插入
-- =============================================================================
INSERT OR IGNORE INTO users (
    id, username, display_name, password_hash, role,
    is_active, must_change_password, last_login_at, created_at
) VALUES (
    'usr-seed-admin01', 'willis', '管理员', 'scrypt$2c3240d936e406f27c4a756fab2faea5$fb0ef34097a1a0549d976f7df01bb4073d9e36251dc0fdd766efddfb3d7ee8db', 'admin',
    1, 1, '', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
);

INSERT OR IGNORE INTO users (
    id, username, display_name, password_hash, role,
    is_active, must_change_password, last_login_at, created_at
) VALUES (
    'usr-seed-member1', 'nami', '成员', 'scrypt$1bbe9198deab74db7f563b135f73881b$20222c08a21a155abc351fda23d286b10fc888a96c1e27026ff8bbbb5245a82d', 'member',
    1, 1, '', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
);
