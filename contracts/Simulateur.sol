// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Simulateur d'aller-retour (achat puis revente) sur un routeur type Uniswap v2.
/// @notice Ce contrat n'est JAMAIS déployé. Gâchette injecte son bytecode à une adresse
///         fictive grâce au « state override » d'eth_call, puis l'appelle en lecture seule.
///         Rien n'est envoyé sur la chaîne, rien ne coûte de gaz réel.
/// @dev    Il mesure ce qui se passe vraiment : taxe à l'achat, taxe à la revente,
///         revente bloquée (honeypot), gaz consommé de chaque côté.

interface IRouteur {
    function getAmountsOut(uint256 montant, address[] calldata chemin) external view returns (uint256[] memory);
    function swapExactETHForTokensSupportingFeeOnTransferTokens(
        uint256 minimum, address[] calldata chemin, address vers, uint256 echeance
    ) external payable;
    function swapExactTokensForETHSupportingFeeOnTransferTokens(
        uint256 montant, uint256 minimum, address[] calldata chemin, address vers, uint256 echeance
    ) external;
}

interface IJeton {
    function balanceOf(address compte) external view returns (uint256);
}

contract Simulateur {
    struct Resultat {
        bool achatOk;
        bool venteOk;
        uint256 attenduAchat;   // jetons annoncés par le routeur (sans taxe)
        uint256 recuAchat;      // jetons réellement arrivés
        uint256 attenduVente;   // BNB annoncés pour la revente
        uint256 recuVente;      // BNB réellement revenus
        uint256 gazAchat;
        uint256 gazVente;
        bytes raison;           // message d'erreur brut si un côté échoue
    }

    receive() external payable {}

    function simuler(address routeur, address jeton, address wbnb)
        external
        payable
        returns (Resultat memory r)
    {
        IRouteur rt = IRouteur(routeur);
        address[] memory aller = new address[](2);
        aller[0] = wbnb;
        aller[1] = jeton;

        // --- Achat ---------------------------------------------------------
        try rt.getAmountsOut(msg.value, aller) returns (uint256[] memory m) {
            r.attenduAchat = m[1];
        } catch (bytes memory e) {
            r.raison = e;
            return r;
        }

        uint256 avant = IJeton(jeton).balanceOf(address(this));
        uint256 g = gasleft();
        try rt.swapExactETHForTokensSupportingFeeOnTransferTokens{value: msg.value}(
            0, aller, address(this), block.timestamp
        ) {
            r.gazAchat = g - gasleft();
            r.achatOk = true;
        } catch (bytes memory e) {
            r.raison = e;
            return r;
        }
        r.recuAchat = IJeton(jeton).balanceOf(address(this)) - avant;
        if (r.recuAchat == 0) return r;

        // --- Approbation (appel brut : certains jetons ne renvoient pas de booléen)
        (bool ok, bytes memory ret) = jeton.call(
            abi.encodeWithSignature("approve(address,uint256)", routeur, type(uint256).max)
        );
        if (!ok || (ret.length > 0 && !abi.decode(ret, (bool)))) {
            r.raison = bytes("approbation refusee");
            return r;
        }

        // --- Revente -------------------------------------------------------
        address[] memory retour = new address[](2);
        retour[0] = jeton;
        retour[1] = wbnb;
        try rt.getAmountsOut(r.recuAchat, retour) returns (uint256[] memory m) {
            r.attenduVente = m[1];
        } catch (bytes memory e) {
            r.raison = e;
            return r;
        }

        uint256 bnbAvant = address(this).balance;
        g = gasleft();
        try rt.swapExactTokensForETHSupportingFeeOnTransferTokens(
            r.recuAchat, 0, retour, address(this), block.timestamp
        ) {
            r.gazVente = g - gasleft();
            r.venteOk = true;
            r.recuVente = address(this).balance - bnbAvant;
        } catch (bytes memory e) {
            r.raison = e;
        }
    }
}
