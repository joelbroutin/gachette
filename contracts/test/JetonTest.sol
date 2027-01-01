// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Jeton de test réglable : normal, taxé, ou piège (revente bloquée).
/// @notice Sert uniquement aux tests d'intégration de Gâchette sur une chaîne locale.
contract JetonTest {
    string public name;
    string public symbol;
    uint8 public constant decimals = 18;
    uint256 public totalSupply;

    address public proprietaire;
    address public paire;
    uint16 public taxeAchatBps;
    uint16 public taxeVenteBps;
    bool public venteBloquee;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed de, address indexed vers, uint256 montant);
    event Approval(address indexed proprio, address indexed autorise, uint256 montant);

    constructor(string memory n, string memory s, uint256 offre) {
        name = n;
        symbol = s;
        proprietaire = msg.sender;
        totalSupply = offre;
        balanceOf[msg.sender] = offre;
        emit Transfer(address(0), msg.sender, offre);
    }

    modifier seulProprio() {
        require(msg.sender == proprietaire, "proprio");
        _;
    }

    function regler(address p, uint16 achat, uint16 vente, bool bloque) external seulProprio {
        paire = p;
        taxeAchatBps = achat;
        taxeVenteBps = vente;
        venteBloquee = bloque;
    }

    function approve(address s, uint256 m) external returns (bool) {
        allowance[msg.sender][s] = m;
        emit Approval(msg.sender, s, m);
        return true;
    }

    function transfer(address vers, uint256 m) external returns (bool) {
        _transferer(msg.sender, vers, m);
        return true;
    }

    function transferFrom(address de, address vers, uint256 m) external returns (bool) {
        uint256 a = allowance[de][msg.sender];
        if (a != type(uint256).max) {
            require(a >= m, "allowance");
            allowance[de][msg.sender] = a - m;
        }
        _transferer(de, vers, m);
        return true;
    }

    function _transferer(address de, address vers, uint256 m) internal {
        require(balanceOf[de] >= m, "solde");
        uint256 taxe;
        bool exempte = de == proprietaire || vers == proprietaire;
        if (!exempte && paire != address(0)) {
            if (vers == paire) {
                require(!venteBloquee, "vente interdite");
                taxe = (m * taxeVenteBps) / 10_000;
            } else if (de == paire) {
                taxe = (m * taxeAchatBps) / 10_000;
            }
        }
        balanceOf[de] -= m;
        balanceOf[vers] += m - taxe;
        emit Transfer(de, vers, m - taxe);
        if (taxe > 0) {
            balanceOf[proprietaire] += taxe;
            emit Transfer(de, proprietaire, taxe);
        }
    }
}
