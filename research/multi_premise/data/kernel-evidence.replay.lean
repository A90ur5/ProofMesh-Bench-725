import HeathBrownAlgebraicKit
import CircleMethodSieveKit
import VaughanConsumer
import EvidenceCases
import ControlCertificates
import MultiPremiseCases

theorem evidence_0 : Parity725.EvidenceCases.K3FromSquareTruncation :=
  fun {R : Type} (D : Parity725.HeathBrownKit.DirichletRing R) (mu_le lam zeta bigL : R) (_h_lam_zeta : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D lam zeta) bigL) (_h_sq : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta)) (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta))) lam) (@Parity725.HeathBrownKit.DirichletRing.zero R D)) => @Parity725.HeathBrownKit.heath_brown_k3_identity R D mu_le lam zeta bigL _h_lam_zeta (@Parity725.EvidenceCases.cube_truncation_of_square R D mu_le lam zeta _h_sq)
#print axioms evidence_0

theorem evidence_1 : Parity725.EvidenceCases.K3FromSquareTruncation :=
  fun {R : Type} (D : Parity725.HeathBrownKit.DirichletRing R) (mu_le lam zeta bigL : R) (_h_lam_zeta : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D lam zeta) bigL) (_h_sq : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta)) (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta))) lam) (@Parity725.HeathBrownKit.DirichletRing.zero R D)) => @Parity725.HeathBrownKit.heath_brown_k3_identity R D mu_le lam zeta bigL _h_lam_zeta (@Parity725.MultiPremiseCases.cube_truncation_alt R D mu_le lam zeta _h_sq)
#print axioms evidence_1

theorem evidence_2 : Parity725.EvidenceCases.K3FromSquareTruncation :=
  fun {R : Type} (D : Parity725.HeathBrownKit.DirichletRing R) (mu_le lam zeta bigL : R) (_h_lam_zeta : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D lam zeta) bigL) (_h_sq : @Eq R (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.DirichletRing.mul R D (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta)) (@Parity725.HeathBrownKit.sub R D (@Parity725.HeathBrownKit.DirichletRing.one R D) (@Parity725.HeathBrownKit.DirichletRing.mul R D mu_le zeta))) lam) (@Parity725.HeathBrownKit.DirichletRing.zero R D)) => @Parity725.HeathBrownKit.heath_brown_k3_identity R D mu_le lam zeta bigL _h_lam_zeta (@Parity725.MultiPremiseCases.cube_truncation_via_hidden R D mu_le lam zeta _h_sq)
#print axioms evidence_2
