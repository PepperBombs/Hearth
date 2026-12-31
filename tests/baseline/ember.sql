BEGIN TRANSACTION;
CREATE TABLE conversations (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO "conversations" VALUES('conv_03fec74ba4e9043cdf080476ccb106ac','USER_plain','2026-12-31T18:54:43.109973Z','2026-12-31T18:54:43.117944Z');
INSERT INTO "conversations" VALUES('conv_7163d73ae034ddf3f688d513c9a9d827','USER_single','2026-12-31T18:54:43.124743Z','2026-12-31T18:54:43.127724Z');
INSERT INTO "conversations" VALUES('conv_71e41434d2966b33a01c81625235c035','USER_pair','2026-12-31T18:54:43.164829Z','2026-12-31T18:54:43.167925Z');
INSERT INTO "conversations" VALUES('conv_1fa2589376ff77a50c8b397513142cb3','USER_erased','2026-12-31T18:54:43.250318Z','2026-12-31T18:54:43.253462Z');
INSERT INTO "conversations" VALUES('conv_e792580c91972f5bdd205d72c275d610','USER_mixed_last','2026-12-31T18:54:43.333514Z','2026-12-31T18:54:43.336737Z');
INSERT INTO "conversations" VALUES('conv_ec08f01874987d01c2e5ed7c50e33c14','USER_mixed_first','2026-12-31T18:54:43.472681Z','2026-12-31T18:54:43.475472Z');
CREATE TABLE messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL REFERENCES conversations ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL,
    stop_reason TEXT,
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK (withdrawn = 0 OR text = ''),
    created_at TEXT NOT NULL
);
INSERT INTO "messages" VALUES(1,'msg_6893b7a99da328faaceed8a3cdee7c14','conv_03fec74ba4e9043cdf080476ccb106ac','user','USER_plain',NULL,0,'2026-12-31T18:54:43.117944Z');
INSERT INTO "messages" VALUES(2,'msg_f13a69aad60a3e6fc47f661524d3ab72','conv_03fec74ba4e9043cdf080476ccb106ac','assistant','ANSWER_plain','complete',0,'2026-12-31T18:54:43.117944Z');
INSERT INTO "messages" VALUES(3,'msg_b4c45999c6b3b5b50b3e324e7ecfc0c4','conv_7163d73ae034ddf3f688d513c9a9d827','user','USER_single',NULL,0,'2026-12-31T18:54:43.127724Z');
INSERT INTO "messages" VALUES(4,'msg_9561526bd0e237e90c3d13a96f0b9ce6','conv_7163d73ae034ddf3f688d513c9a9d827','assistant','ANSWER_single SRC_S','complete',0,'2026-12-31T18:54:43.127724Z');
INSERT INTO "messages" VALUES(5,'msg_71be1a62f6b9ee1c0dc97aacf6f10ee8','conv_71e41434d2966b33a01c81625235c035','user','USER_pair',NULL,0,'2026-12-31T18:54:43.167925Z');
INSERT INTO "messages" VALUES(6,'msg_1ef160b921966cb469636c4ffeb6077f','conv_71e41434d2966b33a01c81625235c035','assistant','ANSWER_pair SRC_P SRC_Q','complete',0,'2026-12-31T18:54:43.167925Z');
INSERT INTO "messages" VALUES(7,'msg_fe55c569375ef76a24f6f431ef4322e5','conv_1fa2589376ff77a50c8b397513142cb3','user','USER_erased',NULL,0,'2026-12-31T18:54:43.253462Z');
INSERT INTO "messages" VALUES(8,'msg_6300507ed555b1d9d346045117cf560c','conv_1fa2589376ff77a50c8b397513142cb3','assistant','','complete',1,'2026-12-31T18:54:43.253462Z');
INSERT INTO "messages" VALUES(9,'msg_3816029f1bd68ba8b0e4ff889d7643ee','conv_e792580c91972f5bdd205d72c275d610','user','USER_mixed_last',NULL,0,'2026-12-31T18:54:43.336737Z');
INSERT INTO "messages" VALUES(10,'msg_e3eefa7e072dad074ef1994099b18ba6','conv_e792580c91972f5bdd205d72c275d610','assistant','ANSWER_mixed_last SRC_M SRC_N','complete',0,'2026-12-31T18:54:43.336737Z');
INSERT INTO "messages" VALUES(11,'msg_55b38c8cd5b0a53c7eecad14da965eb9','conv_ec08f01874987d01c2e5ed7c50e33c14','user','USER_mixed_first',NULL,0,'2026-12-31T18:54:43.475472Z');
INSERT INTO "messages" VALUES(12,'msg_9f2efd39507d381a279c906ae5b57217','conv_ec08f01874987d01c2e5ed7c50e33c14','assistant','ANSWER_mixed_first SRC_N SRC_M','complete',0,'2026-12-31T18:54:43.475472Z');
CREATE TABLE sources (
    message_id TEXT NOT NULL REFERENCES messages (message_id) ON DELETE CASCADE,
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fields TEXT NOT NULL,
    PRIMARY KEY (message_id, memory_id, version, fields)
);
INSERT INTO "sources" VALUES('msg_9561526bd0e237e90c3d13a96f0b9ce6','mem_4f2b7d9ae00f6f67d211aae847548a95',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_1ef160b921966cb469636c4ffeb6077f','mem_d4a8c877d36f205f8fdcb69a3c526a4a',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_1ef160b921966cb469636c4ffeb6077f','mem_7cdd7947889c8a2c8ce00e3f5ea815ee',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_6300507ed555b1d9d346045117cf560c','mem_1a018663b45b96fcb3cb9bbc204b308d',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_e3eefa7e072dad074ef1994099b18ba6','mem_25e7b29097345d8f81d685f818318aff',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_e3eefa7e072dad074ef1994099b18ba6','mem_d2db116a367a057b53c9931d81510329',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_9f2efd39507d381a279c906ae5b57217','mem_d2db116a367a057b53c9931d81510329',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_9f2efd39507d381a279c906ae5b57217','mem_25e7b29097345d8f81d685f818318aff',1,'["title", "body", "assertion_status"]');
CREATE INDEX messages_by_conversation ON messages (conversation_id, seq);
CREATE INDEX sources_by_memory ON sources (memory_id, version);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('messages',12);
COMMIT;
PRAGMA user_version = 1;
