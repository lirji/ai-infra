-- 单个模型一次请求完成整卷，按请求保存一条费用和配对逐题结果。
insert into evaluation_case(dataset,code,title,prompt,expected) values
('infra-holdout-v1','paper','独立判断题',
'判断正误，只输出12个T或F。1.17×13=221。2.99是质数。3.甲⊆乙且乙⊆丙则甲⊆丙。4.有些甲是乙则所有甲是乙。5.二进制1011等于十进制11。6.集合{1,2}有3个子集。7.公平抛币3次恰2正的概率为3/8。8.0.9小于0.11。9.HTTP 429表示请求过多。10.缓存命中保证数据最新。11.幂等保证网络只发送一次。12.租约过期不代表旧进程已停止。',
'TFTFTFTFTFFT');
alter table evaluation_sample add column details jsonb;
comment on column evaluation_sample.details is '固定试卷的逐题得分和输出格式判定，不含模型回答原文';
