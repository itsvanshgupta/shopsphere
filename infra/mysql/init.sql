-- Create ShopSphere databases with UTF-8 (utf8mb4) support
CREATE DATABASE IF NOT EXISTS userdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS productdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS orderdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS paymentdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS notificationdb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS aidb
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

-- Grant access to the application user (matches DB_USER=shop in .env)
GRANT ALL PRIVILEGES ON userdb.* TO 'shop'@'%';
GRANT ALL PRIVILEGES ON productdb.* TO 'shop'@'%';
GRANT ALL PRIVILEGES ON orderdb.* TO 'shop'@'%';
GRANT ALL PRIVILEGES ON paymentdb.* TO 'shop'@'%';
GRANT ALL PRIVILEGES ON notificationdb.* TO 'shop'@'%';
GRANT ALL PRIVILEGES ON aidb.* TO 'shop'@'%';

FLUSH PRIVILEGES;
