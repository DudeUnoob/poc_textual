# Pstack model policy

Use this policy for pstack role selection in this repository. It takes precedence over pstack's bundled role defaults. Read it from the checkout when running pstack directly or through an agent.

**Budget** — Medium, with high as the preferred reasoning level for the parent session when configurable.

**Model selection** — `inherit-parent` means use the active session's model and its effective reasoning level. When the harness can inherit those settings, leave delegate overrides unset. When it requires explicit settings, reuse the parent settings if the harness exposes them and accepts them. If delegation is unavailable, carry out the role in the active session. If the parent settings are unavailable to delegates, use the active session for that role.

| Role | Model preference |
| --- | --- |
| Feature and refactoring | `inherit-parent` |
| Bug fix | `inherit-parent` |
| Performance issue | `inherit-parent` |
| Hillclimb | `inherit-parent` |
| Judgment and prose | `inherit-parent` |
| Arena runners | Three seats on `inherit-parent` |
| Arena cross-judge pool | Two `inherit-parent` entries, so neither is eligible as a cross-vendor judge |
| Swarm workers | `inherit-parent` |
| Interrogate reviewers | Three seats on `inherit-parent` |

The role map sets preferences for work already authorized to use delegation. Follow the active harness's delegation permissions and limits. When independent seats cannot run, report the coverage you actually achieved.

Keep changes to this repository's model policy here so every harness reads the same map.
