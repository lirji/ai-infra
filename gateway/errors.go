package main

// 公开错误码是接口契约，各阶段共享相同语义。
const (
	errPolicyUnavailable  = "policy_unavailable"
	errStorageUnavailable = "storage_unavailable"
	errConcurrency        = "gateway_concurrency_limit"
	errInvalidRequest     = "invalid_request"
	errQuotaExhausted     = "quota_exhausted"
	errQuotaUnavailable   = "quota_unavailable"
	errProviderDisabled   = "provider_disabled"
	errInvalidKey         = "invalid_key"
)
