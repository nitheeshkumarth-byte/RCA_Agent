package rca
import rego.v1
default allow := false
allow if {
 input.environment == "synthetic"
 input.root_cause == "H1"
 input.pages >= 4
 input.pages <= 256
 input.patch == sprintf("PRAGMA max_page_count=%d;", [input.pages])
}
