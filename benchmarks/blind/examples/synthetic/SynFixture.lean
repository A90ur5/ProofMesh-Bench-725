/-!
# SynFixture（合成夹具，非正式题）

`benchmarks/blind/examples/synthetic/master.json` 的虚构来源：抽象命题 `P Q R S T U V W X Y Z`
上的玩具声明，用来演示封存、发布、泄漏检查、冻结、评分与复算。
全部以 `axiom` 声明：它不是数学题，不参与任何正式盲测，只用于流程演示。
-/

namespace SynFixture

axiom P : Prop
axiom Q : Prop
axiom R : Prop
axiom S : Prop
axiom T : Prop
axiom U : Prop
axiom V : Prop
axiom W : Prop
axiom X : Prop
axiom Y : Prop
axiom Z : Prop

axiom syn_fact_P : P
axiom syn_fact_Q : Q
axiom syn_fact_S : S
axiom syn_fact_U : U

axiom hidden_bridge_alpha (hP : P) (hQ : Q) : R
axiom hidden_bridge_beta (hP : P) (hQ : Q) (hS : S) : T
axiom hidden_bridge_zeta (hP : P) (hU : U) : V
axiom hidden_bridge_eta (hP : P) (hQ : Q) : Z
axiom hidden_bridge_iota (hP : P) (hQ : Q) : Y
axiom hidden_step_epsilon (hP : P) : Q
axiom syn_mid_5 (hP : P) : Q
axiom syn_finish_5 (hQ : Q) : W
axiom syn_loop_4 (hR : R) : R
axiom syn_equiv_8 : P ↔ R
axiom syn_special_10 (hP : P) (hExtra : X) : R

end SynFixture
