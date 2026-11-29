// Package ratelimit implements a token-bucket limiter for the public API gateway.
package ratelimit

import (
	"sync"
	"time"
)

// Defaults for anonymous clients: bursts of 50 requests, refilled at 10 requests per second.
const (
	DefaultBurst      = 50
	DefaultRefillRate = 10
)

type Bucket struct {
	mu     sync.Mutex
	tokens float64
	last   time.Time
}

// Allow reports whether one request may pass now and consumes a token if so.
func (b *Bucket) Allow(now time.Time) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.tokens = min(DefaultBurst, b.tokens+now.Sub(b.last).Seconds()*DefaultRefillRate)
	b.last = now
	if b.tokens < 1 {
		return false
	}
	b.tokens--
	return true
}
