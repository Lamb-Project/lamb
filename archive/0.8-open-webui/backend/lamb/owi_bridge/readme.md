    This folder will contain the code to access and modify the owi native tables from the lamb backend.
    Tables used

    -- 
    CREATE TABLE "user" (
        "id" VARCHAR(255) NOT NULL,
        "name" VARCHAR(255) NOT NULL,
        "email" VARCHAR(255) NOT NULL,
        "role" VARCHAR(255) NOT NULL,
        "profile_image_url" TEXT NOT NULL NOT NULL,
        "api_key" VARCHAR(255),
        "created_at" INTEGER NOT NULL NOT NULL,
        "updated_at" INTEGER NOT NULL NOT NULL,
        "last_active_at" INTEGER NOT NULL NOT NULL,
        "settings" TEXT,
        "info" TEXT,
        "oauth_sub" TEXT
    );

    CREATE UNIQUE INDEX "user_api_key" ON "user" ("api_key");
    CREATE UNIQUE INDEX "user_id" ON "user" ("id");
    CREATE UNIQUE INDEX "user_oauth_sub" ON "user" ("oauth_sub");

    CREATE TABLE "auth" (
        "id" VARCHAR(255) NOT NULL,
        "email" VARCHAR(255) NOT NULL, 
        "password" TEXT NOT NULL NOT NULL,
        "active" INTEGER NOT NULL
    );

    CREATE UNIQUE INDEX "auth_id" ON "auth" ("id");


    CREATE TABLE "group" (
        id TEXT NOT NULL,   
        user_id TEXT, 
        name TEXT, 
        description TEXT, 
        data JSON, 
        meta JSON, 
        permissions JSON, 
        user_ids JSON, 
        created_at BIGINT, 
        updated_at BIGINT, 
        PRIMARY KEY (id), 
        UNIQUE (id)
    );
    ->  user_id -> user.id OWNER 
    ->  user_ids -> array of user_id 

{"read": {"group_ids": [], "user_ids": []}, "write": {"group_ids": [], "user_ids": []}}


CREATE TABLE LAMB_assistant_publish (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        assistant_id INTEGER NOT NULL,
                        assistant_name TEXT NOT NULL,
                        assistant_owner TEXT NOT NULL,
                        group_id TEXT NOT NULL,
                        group_name TEXT NOT NULL,
                        oauth_consumer_name TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        UNIQUE(assistant_id, group_id)
                    )
