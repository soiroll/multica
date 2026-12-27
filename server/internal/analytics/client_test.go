package analytics

import "testing"

func TestNewFromEnvDoesNotEnableNetworkAnalytics(t *testing.T) {
	t.Setenv("POSTHOG_API_KEY", "configured-but-must-be-ignored")
	t.Setenv("POSTHOG_HOST", "https://invalid.example.invalid")
	t.Setenv("ANALYTICS_DISABLED", "false")
	client := NewFromEnv()
	if _, ok := client.(NoopClient); !ok {
		t.Fatalf("NewFromEnv returned %T, want NoopClient", client)
	}
	client.Capture(Event{Name: "signup", DistinctID: "never-send"})
	client.Close()
}

func TestEmailDomain(t *testing.T) {
	cases := map[string]string{
		"a@example.com":      "example.com",
		"user@Company.co.uk": "company.co.uk",
		"":                   "",
		"no-at":              "",
		"trailing@":          "",
	}
	for in, want := range cases {
		if got := emailDomain(in); got != want {
			t.Errorf("emailDomain(%q) = %q, want %q", in, got, want)
		}
	}
}
