package com.lrj.platform.conversation;

/** 仅给独立候选进程设置真实检索预算，基线沿用旧行为。 */
public final class ReplayBudget {
    public static void configure(RagPromptAugmenter rag) {
        rag.dynamicBudget(3000);
    }
}
