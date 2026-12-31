BEGIN TRANSACTION;
CREATE TABLE conversations (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO "conversations" VALUES('conv_f93d2d81151203533ac05ab1b60a20db','USER_plain','2026-12-31T19:13:00.890569Z','2026-12-31T19:13:00.898486Z');
INSERT INTO "conversations" VALUES('conv_5c99c8e4f5f805e96fb3eb7db8218872','USER_single','2026-12-31T19:13:00.905742Z','2026-12-31T19:13:00.908942Z');
INSERT INTO "conversations" VALUES('conv_43621bbd14dd169b03852b22eb866fe1','USER_pair','2026-12-31T19:13:00.948789Z','2026-12-31T19:13:00.952549Z');
INSERT INTO "conversations" VALUES('conv_e8eea1ab2709b0cfe2d912caf099dc8c','USER_erased','2026-12-31T19:13:01.037200Z','2026-12-31T19:13:01.040707Z');
INSERT INTO "conversations" VALUES('conv_3d008513cd475f63e2474d433ae2c142','USER_mixed_last','2026-12-31T19:13:01.124701Z','2026-12-31T19:13:01.128205Z');
INSERT INTO "conversations" VALUES('conv_0c8431f5ceb9627434215cd64b57801f','USER_mixed_first','2026-12-31T19:13:01.263057Z','2026-12-31T19:13:01.266389Z');
INSERT INTO "conversations" VALUES('conv_0456245a1fa62987ffa8ef13574a1a49','USER_renewed','2026-12-31T19:13:01.413124Z','2026-12-31T19:13:01.416521Z');
INSERT INTO "conversations" VALUES('conv_e8b708b12f02cb15019146aa3004513b','USER_twice','2026-12-31T19:13:01.547682Z','2026-12-31T19:13:01.550690Z');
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
INSERT INTO "messages" VALUES(1,'msg_a3e0bf3c724c6b324e2ecda58582e6c7','conv_f93d2d81151203533ac05ab1b60a20db','user','USER_plain',NULL,0,'2026-12-31T19:13:00.898486Z');
INSERT INTO "messages" VALUES(2,'msg_bfbc3e2b1019b2beb03aea08b7f6ca80','conv_f93d2d81151203533ac05ab1b60a20db','assistant','ANSWER_plain','complete',0,'2026-12-31T19:13:00.898486Z');
INSERT INTO "messages" VALUES(3,'msg_2ab4c8a815b1fd4a5313059fee245771','conv_5c99c8e4f5f805e96fb3eb7db8218872','user','USER_single',NULL,0,'2026-12-31T19:13:00.908942Z');
INSERT INTO "messages" VALUES(4,'msg_2cdc5d2c0175284fb7960097d546d90b','conv_5c99c8e4f5f805e96fb3eb7db8218872','assistant','ANSWER_single SRC_S','complete',0,'2026-12-31T19:13:00.908942Z');
INSERT INTO "messages" VALUES(5,'msg_e8df6a13626867cb42390db77258c8c5','conv_43621bbd14dd169b03852b22eb866fe1','user','USER_pair',NULL,0,'2026-12-31T19:13:00.952549Z');
INSERT INTO "messages" VALUES(6,'msg_73af33aba6f552a937912cd9d73cce2e','conv_43621bbd14dd169b03852b22eb866fe1','assistant','ANSWER_pair SRC_P SRC_Q','complete',0,'2026-12-31T19:13:00.952549Z');
INSERT INTO "messages" VALUES(7,'msg_b2645554688f918dcdd76916954b3923','conv_e8eea1ab2709b0cfe2d912caf099dc8c','user','USER_erased',NULL,0,'2026-12-31T19:13:01.040707Z');
INSERT INTO "messages" VALUES(8,'msg_02a9616761b17933637fc70322a66b2a','conv_e8eea1ab2709b0cfe2d912caf099dc8c','assistant','','complete',1,'2026-12-31T19:13:01.040707Z');
INSERT INTO "messages" VALUES(9,'msg_a4e0d03fe1e30e20fbcbe8104c7d1c22','conv_3d008513cd475f63e2474d433ae2c142','user','USER_mixed_last',NULL,0,'2026-12-31T19:13:01.128205Z');
INSERT INTO "messages" VALUES(10,'msg_ab25b7da4215a668fa29b227dc6ea0f7','conv_3d008513cd475f63e2474d433ae2c142','assistant','ANSWER_mixed_last SRC_M SRC_N','complete',0,'2026-12-31T19:13:01.128205Z');
INSERT INTO "messages" VALUES(11,'msg_3dd0a18aa8a1dad9f6c4297fcd42efc8','conv_0c8431f5ceb9627434215cd64b57801f','user','USER_mixed_first',NULL,0,'2026-12-31T19:13:01.266389Z');
INSERT INTO "messages" VALUES(12,'msg_589b0fe189af517fac38de997cd3be7c','conv_0c8431f5ceb9627434215cd64b57801f','assistant','ANSWER_mixed_first SRC_N SRC_M','complete',0,'2026-12-31T19:13:01.266389Z');
INSERT INTO "messages" VALUES(13,'msg_5f86a27e15f89276018e8215572d77d4','conv_0456245a1fa62987ffa8ef13574a1a49','user','USER_renewed',NULL,0,'2026-12-31T19:13:01.416521Z');
INSERT INTO "messages" VALUES(14,'msg_6e589d479e3602b1bab89a1bcb311ce3','conv_0456245a1fa62987ffa8ef13574a1a49','assistant','ANSWER_renewed SRC_T','complete',0,'2026-12-31T19:13:01.416521Z');
INSERT INTO "messages" VALUES(15,'msg_7b1b239e2bdc38bc9a196a7df8e5be9b','conv_e8b708b12f02cb15019146aa3004513b','user','USER_twice',NULL,0,'2026-12-31T19:13:01.550690Z');
INSERT INTO "messages" VALUES(16,'msg_d919ad4fcd02ad2daf796e854c888e50','conv_e8b708b12f02cb15019146aa3004513b','assistant','ANSWER_twice SRC_U','complete',0,'2026-12-31T19:13:01.550690Z');
CREATE TABLE sources (
    message_id TEXT NOT NULL REFERENCES messages (message_id) ON DELETE CASCADE,
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fields TEXT NOT NULL,
    PRIMARY KEY (message_id, memory_id, version, fields)
);
INSERT INTO "sources" VALUES('msg_2cdc5d2c0175284fb7960097d546d90b','mem_242a0755ee43db5344af483ebb541983',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_73af33aba6f552a937912cd9d73cce2e','mem_5da43e18d8d82ea1de51a688d9849ed5',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_73af33aba6f552a937912cd9d73cce2e','mem_90acafc36186975371e44b0152e6b372',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_02a9616761b17933637fc70322a66b2a','mem_a2aa9d62ad1be802c9eba9ada7fd3632',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_ab25b7da4215a668fa29b227dc6ea0f7','mem_c7b18cb65fb6440b20270d64377b00b2',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_ab25b7da4215a668fa29b227dc6ea0f7','mem_6291f3f49c65252833abcaa6e015126c',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_589b0fe189af517fac38de997cd3be7c','mem_6291f3f49c65252833abcaa6e015126c',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_589b0fe189af517fac38de997cd3be7c','mem_c7b18cb65fb6440b20270d64377b00b2',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_6e589d479e3602b1bab89a1bcb311ce3','mem_77945bd0074d2364780abdc3445335ae',1,'["title", "body", "assertion_status"]');
INSERT INTO "sources" VALUES('msg_d919ad4fcd02ad2daf796e854c888e50','mem_ac27a90a5d541b48dc455f6f46cc5aa9',1,'["title", "body", "assertion_status"]');
CREATE INDEX messages_by_conversation ON messages (conversation_id, seq);
CREATE INDEX sources_by_memory ON sources (memory_id, version);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('messages',16);
COMMIT;
PRAGMA user_version = 1;
